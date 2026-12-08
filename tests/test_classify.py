"""Phase 3 tests: classification with synthetic snapshot series (roadmap section 7).

The five cases from the roadmap: a clear trending case, a rare-uploader fallback,
an evergreen with no recent uploads, a live stream skipped, and a Short compared
only with Shorts. Plus floors, strong evergreen, reruns, warm-up and the
channel-baseline fallback.

Run:  python -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import classify  # noqa: E402
import db  # noqa: E402
from fetch import load_settings  # noqa: E402

NOW = datetime(2026, 12, 20, 0, 30, tzinfo=timezone.utc)   # 06:00 IST
TODAY = "2026-12-20"
DAYS_TRACKED = 28


def iso(t):
    return t.isoformat().replace("+00:00", "Z")


class Builder:
    def __init__(self, conn):
        self.conn = conn

    def channel(self, cid, niche="N1", subs=100_000):
        self.conn.execute("INSERT INTO channels (channel_id, name, niche) VALUES (?, ?, ?)",
                          (cid, cid, niche))
        self.conn.execute("INSERT INTO channel_snapshots (channel_id, snap_date, subscribers) "
                          "VALUES (?, ?, ?)", (cid, TODAY, subs))

    def video(self, vid, cid, published_ago_h, views_fn, fmt="long", live="none",
              days_tracked=DAYS_TRACKED):
        published = NOW - timedelta(hours=published_ago_h)
        self.conn.execute("""INSERT INTO videos (video_id, channel_id, published_at, format,
                             live_state, last_seen) VALUES (?, ?, ?, ?, ?, ?)""",
                          (vid, cid, iso(published), fmt, live, iso(NOW)))
        for k in range(days_tracked):
            t = NOW - timedelta(days=k)
            if t < published:
                break
            age_h = (t - published).total_seconds() / 3600
            self.conn.execute("INSERT INTO video_snapshots (video_id, snap_time, views) "
                              "VALUES (?, ?, ?)", (vid, iso(t), int(views_fn(age_h))))


def per_day(n, base=0):
    return lambda age_h: base + n * age_h / 24


def tags(conn):
    return {(v, t): (b, r) for v, t, b, r in conn.execute(
        "SELECT video_id, tag, basis, ratio FROM video_tags WHERE tag_date=?", (TODAY,))}


def score(conn, vid):
    return conn.execute("SELECT outlier, basis FROM video_scores WHERE video_id=? AND score_date=?",
                        (vid, TODAY)).fetchone()


class ClassifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings = load_settings()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "t.sqlite")
        self.b = Builder(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def run_classify(self):
        self.conn.commit()
        return classify.classify(self.conn, self.settings, now=NOW)

    # -- the five roadmap cases --------------------------------------------

    def test_clear_trending_channel_norm(self):
        b = self.b
        b.channel("C1")
        # 10 earlier long videos, each gaining 100 views/day (4.2 views/hour).
        for i in range(10):
            b.video(f"p{i}", "C1", published_ago_h=24 * (11 + i) + 6, views_fn=per_day(100))
        # New video, 60 h old: 1,000 -> 6,000 in the last 24 h (208 views/hour).
        b.video("hot", "C1", 60, lambda a: 300 if a < 24 else (1000 if a < 48 else 6000))
        self.run_classify()
        basis, ratio = tags(self.conn)[("hot", "trending")]
        self.assertEqual(basis, "channel_norm")
        self.assertAlmostEqual(ratio, (5000 / 24) / (100 / 24), places=1)  # 50x

    def test_rare_uploader_uses_subscriber_fallback(self):
        b = self.b
        b.channel("rare", niche="N2", subs=50_000)
        b.video("rare_old", "rare", 24 * 10, per_day(50))           # only 1 earlier video
        b.video("rare_new", "rare", 60, lambda a: 300 if a < 24 else (1000 if a < 48 else 6000))
        for i in range(5):                                           # niche peers, modest
            b.channel(f"peer{i}", niche="N2", subs=100_000)
            b.video(f"peer_new{i}", f"peer{i}", 60,
                    lambda a: 100 if a < 24 else (300 if a < 48 else 500))
        self.run_classify()
        t = tags(self.conn)
        self.assertEqual(t[("rare_new", "trending")][0], "subs_fallback")
        self.assertNotIn(("peer_new0", "trending"), t)               # 200 views < floor

    def test_evergreen_with_no_recent_uploads(self):
        b = self.b
        b.channel("quiet")
        for i in range(12):                                          # old catalogue: 100/day
            b.video(f"old{i}", "quiet", 24 * (200 + 10 * i), per_day(100, base=50_000))
        b.video("classic", "quiet", 24 * 300, per_day(1000, base=50_000))  # 1,000/day
        self.run_classify()
        t = tags(self.conn)
        basis, ratio = t[("classic", "evergreen")]
        self.assertEqual(basis, "old_catalogue")
        self.assertAlmostEqual(ratio, 7000 / (3 * 700), places=2)
        self.assertNotIn(("old0", "evergreen"), t)
        self.assertAlmostEqual(score(self.conn, "old0")[0], 700 / 2100, places=2)

    def test_live_stream_skipped(self):
        b = self.b
        b.channel("C1")
        for i in range(10):
            b.video(f"p{i}", "C1", 24 * (11 + i) + 6, per_day(100))
        b.video("stream", "C1", 30, per_day(50_000), live="live")
        b.video("soon", "C1", 2, lambda a: 0, live="upcoming")
        self.run_classify()
        self.assertIsNone(score(self.conn, "stream"))
        self.assertIsNone(score(self.conn, "soon"))
        self.assertNotIn(("stream", "trending"), tags(self.conn))

    def test_short_compared_only_with_shorts(self):
        b = self.b
        b.channel("mixed")
        for i in range(6):   # Shorts gain 100,000 a week; long videos 1,000 a week
            b.video(f"s{i}", "mixed", 24 * (10 + 5 * i), lambda a: a * 100_000 / 168, fmt="short")
            b.video(f"l{i}", "mixed", 24 * (15 + 5 * i), lambda a: a * 1_000 / 168)
        b.video("long_hit", "mixed", 24 * 20, lambda a: a * 3_000 / 168)
        b.video("short_ok", "mixed", 24 * 12, lambda a: a * 150_000 / 168, fmt="short")
        self.run_classify()
        t = tags(self.conn)
        self.assertEqual(t[("long_hit", "rising")][0], "channel_norm")
        self.assertAlmostEqual(t[("long_hit", "rising")][1], 3.0, places=1)
        self.assertNotIn(("short_ok", "rising"), t)                  # 1.5x of Shorts' norm
        self.assertAlmostEqual(score(self.conn, "short_ok")[0], 1.5, places=1)

    # -- more rules -----------------------------------------------------------

    def test_floor_blocks_small_gains(self):
        b = self.b
        b.channel("tiny")
        for i in range(6):
            b.video(f"t{i}", "tiny", 24 * (15 + 5 * i), lambda a: a * 50 / 168)
        b.video("tiny_hit", "tiny", 24 * 20, lambda a: a * 400 / 168)   # 8x, but 400 < 1,000
        self.run_classify()
        self.assertNotIn(("tiny_hit", "rising"), tags(self.conn))
        self.assertAlmostEqual(score(self.conn, "tiny_hit")[0], 8.0, places=1)

    def test_strong_evergreen(self):
        b = self.b
        b.channel("quiet")
        for i in range(12):
            b.video(f"old{i}", "quiet", 24 * (200 + 10 * i), per_day(100, base=50_000))
        b.video("classic", "quiet", 24 * 300, per_day(1000, base=50_000))
        for d in ("2026-12-13", "2026-12-06"):                       # weeks -1 and -2
            self.conn.execute("INSERT INTO video_tags (video_id, tag_date, tag) "
                              "VALUES ('classic', ?, 'evergreen')", (d,))
        self.run_classify()
        self.assertIn(("classic", "strong_evergreen"), tags(self.conn))

    def test_two_of_four_weeks_is_not_strong(self):
        b = self.b
        b.channel("quiet")
        for i in range(12):
            b.video(f"old{i}", "quiet", 24 * (200 + 10 * i), per_day(100, base=50_000))
        b.video("classic", "quiet", 24 * 300, per_day(1000, base=50_000))
        self.conn.execute("INSERT INTO video_tags (video_id, tag_date, tag) "
                          "VALUES ('classic', '2026-12-13', 'evergreen')")
        self.run_classify()
        t = tags(self.conn)
        self.assertIn(("classic", "evergreen"), t)
        self.assertNotIn(("classic", "strong_evergreen"), t)

    def test_rerun_same_day_replaces(self):
        self.test_clear_trending_channel_norm()
        first = self.conn.execute("SELECT COUNT(*) FROM video_scores").fetchone()[0]
        self.run_classify()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM video_scores").fetchone()[0], first)
        self.assertEqual(len(tags(self.conn)), 1)

    def test_warm_up_needs_history(self):
        b = self.b
        b.channel("C1")
        b.video("new3d", "C1", 72 + 6, per_day(5000), days_tracked=1)   # no 24 h-ago snapshot
        b.video("old", "C1", 24 * 400, per_day(5000), days_tracked=3)   # no 7-day-ago snapshot
        self.run_classify()
        # A row exists (for the site) but with no outlier score yet.
        self.assertEqual(tuple(score(self.conn, "new3d")), (None, None))
        self.assertEqual(tuple(score(self.conn, "old")), (None, None))
        self.assertEqual(len(tags(self.conn)), 0)

    def test_stale_snapshot_not_classified(self):
        b = self.b
        b.channel("C1")
        b.video("gone_quiet", "C1", 24 * 400, per_day(5000))
        self.conn.execute("DELETE FROM video_snapshots WHERE video_id='gone_quiet' AND snap_time=?",
                          (iso(NOW),))  # latest snapshot is 24 h old: fine
        self.conn.execute("DELETE FROM video_snapshots WHERE video_id='gone_quiet' AND snap_time=?",
                          (iso(NOW - timedelta(days=1)),))  # now 48 h old: too stale
        self.run_classify()
        self.assertIsNone(score(self.conn, "gone_quiet"))


    # -- channel baseline fallback (section 7.4) ---------------------------

    def baseline_channel(self, cid, niche="N3", subs=1_000_000, usual=10_000):
        """A channel whose 6 settled videos (60+ days old, no early history) got `usual` views."""
        self.b.channel(cid, niche=niche, subs=subs)
        for i in range(6):
            self.b.video(f"{cid}_old{i}", cid, 24 * (60 + i), lambda a, u=usual: u)

    def test_baseline_used_without_same_age_history(self):
        # 20 ordinary channels: new video 4 h old at 100 views/h = 1% of usual views per hour.
        for i in range(20):
            self.baseline_channel(f"ok{i}")
            self.b.video(f"ok{i}_new", f"ok{i}", 4, lambda a: 100 * a)
        self.baseline_channel("star")
        self.b.video("star_new", "star", 4, lambda a: 1000 * a)        # 10x the usual pace
        self.run_classify()
        basis, ratio = tags(self.conn)[("star_new", "trending")]
        self.assertEqual(basis, "channel_baseline")
        self.assertAlmostEqual(ratio, 10.0, places=1)
        o, b = score(self.conn, "ok0_new")
        self.assertEqual(b, "channel_baseline")
        self.assertAlmostEqual(o, 1.0, places=2)

    def test_baseline_ignores_subscriber_count(self):
        # Same pace relative to usual views: equal scores, whatever the subscribers.
        for i in range(20):
            self.baseline_channel(f"ok{i}")
            self.b.video(f"ok{i}_new", f"ok{i}", 4, lambda a: 100 * a)
        self.baseline_channel("big", subs=8_000_000, usual=50_000)
        self.b.video("big_new", "big", 4, lambda a: 2500 * a)          # 5% of usual per hour
        self.baseline_channel("small", subs=20_000, usual=2_000)
        self.b.video("small_new", "small", 4, lambda a: 100 * a)       # 5% of usual per hour
        self.run_classify()
        self.assertAlmostEqual(score(self.conn, "big_new")[0], 5.0, places=1)
        self.assertAlmostEqual(score(self.conn, "small_new")[0], 5.0, places=1)

    def test_baseline_compares_same_age_only(self):
        # 20 videos at 4 h (1%/h) and 20 at 20 h (5%/h): a 4 h video is judged on the first group.
        for i in range(20):
            self.baseline_channel(f"a{i}")
            self.b.video(f"a{i}_new", f"a{i}", 4, lambda a: 100 * a)
            self.baseline_channel(f"b{i}")
            self.b.video(f"b{i}_new", f"b{i}", 20, lambda a: 500 * a)
        self.baseline_channel("star")
        self.b.video("star_new", "star", 4, lambda a: 300 * a)         # 3%/h at 4 h
        self.run_classify()
        self.assertAlmostEqual(score(self.conn, "star_new")[0], 3.0, places=1)
        self.assertAlmostEqual(score(self.conn, "b0_new")[0], 1.0, places=2)

    def test_small_pool_falls_back_to_subscribers(self):
        # Fewer than 5 same-age videos with a baseline: the subscriber rule is the last resort.
        for i in range(3):
            self.baseline_channel(f"ok{i}")
            self.b.video(f"ok{i}_new", f"ok{i}", 4, lambda a: 100 * a)
        for i in range(5):
            self.b.channel(f"nob{i}", niche="N3", subs=100_000)
            self.b.video(f"nob{i}_new", f"nob{i}", 4, lambda a: 100 * a)
        self.run_classify()
        self.assertEqual(score(self.conn, "ok0_new")[1], "subs_fallback")


class HelperTests(unittest.TestCase):
    def test_age_bands(self):
        self.assertEqual([classify.age_band(h, 0) for h in (1, 6, 11, 12, 23)], [0, 1, 1, 2, 2])
        self.assertEqual(classify.age_band(30, 1), 3)
        self.assertEqual(classify.age_band(100, 2), 4)
        self.assertEqual([classify.rising_band(d) for d in (8, 14, 15, 30, 31, 90)], [0, 0, 1, 1, 2, 2])

    def test_buckets(self):
        bk = [[0, 1], [1, 3], [3, 7]]
        self.assertEqual(classify.trending_bucket(0.5, bk), 0)
        self.assertEqual(classify.trending_bucket(1.0, bk), 1)
        self.assertEqual(classify.trending_bucket(2.9, bk), 1)
        self.assertEqual(classify.trending_bucket(7.9, bk), 2)
        self.assertIsNone(classify.trending_bucket(8.0, bk))

    def test_gain_is_scaled_to_24h(self):
        t0 = NOW
        series = [(t0 - timedelta(hours=30), 0), (t0, 3000)]   # 3,000 in 30 h
        self.assertAlmostEqual(classify.gain(series, 1, 24, classify.WIN_24H), 2400)
        self.assertIsNone(classify.gain([(t0 - timedelta(hours=40), 0), (t0, 1)], 1, 24,
                                        classify.WIN_24H))


if __name__ == "__main__":
    unittest.main()
