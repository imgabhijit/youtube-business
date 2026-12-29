"""Classification tests with synthetic snapshot series (roadmap sections 7, 7.6, 7.7).

Outlier = views / (normal x shape): normal is the median views of the 10 uploads
before the video (same format, needs 5); shape is learned from every channel's young
videos. Tags: trending (0-7 d), rising (8-90 d, still gaining), evergreen (91+ d,
3x recent uploads' weekly gain, steady), strong evergreen. Plus movers windows,
noise floors, live streams, stale data, reruns and the shape table.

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


def add_earlier(b, cid, n=10, views=1000, fmt="long", start_days=70, prefix=None):
    """n settled uploads (70+ days old: outside the shape history) with `views` each."""
    for i in range(n):
        b.video(f"{prefix or cid}_e{i}", cid, 24 * (start_days + 3 * i), lambda a, v=views: v, fmt=fmt)


def add_ordinary(b, n=12, fmt="long"):
    """n channels, each with 10 earlier uploads of 1,000 views and a 60 h old upload that
    reached half of that (100 views at 12 h, 300 at 36 h, 500 at 60 h): the age shape."""
    for i in range(n):
        cid = f"ord{fmt[0]}{i}"
        b.channel(cid)
        add_earlier(b, cid, fmt=fmt)
        b.video(f"{cid}_new", cid, 60, lambda a: 500 * a / 60, fmt=fmt)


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

    def earlier(self, cid, **kw):
        add_earlier(self.b, cid, **kw)

    def ordinary(self, **kw):
        add_ordinary(self.b, **kw)

    # -- outlier: normal and shape ----------------------------------------------

    def test_trending_vs_ten_before_with_shape(self):
        self.ordinary()
        self.b.channel("C1")
        self.earlier("C1")
        self.b.video("hot", "C1", 60, lambda a: 5000 * a / 60)        # 5,000 at 60 h: 10x the expected 500
        self.run_classify()
        basis, ratio = tags(self.conn)[("hot", "trending")]
        self.assertEqual(basis, "prev10")
        self.assertAlmostEqual(ratio, 10.0, places=1)
        normal, n_prev, shape, expected = self.conn.execute(
            "SELECT normal, n_prev, shape, expected FROM video_scores WHERE video_id='hot'").fetchone()
        self.assertEqual((normal, n_prev), (1000, 10))
        self.assertAlmostEqual(shape, 0.5, places=2)
        self.assertAlmostEqual(expected, 500, places=0)
        self.assertAlmostEqual(score(self.conn, "ordl0_new")[0], 1.0, places=2)   # an ordinary one: 1x
        self.assertNotIn(("ordl0_new", "trending"), tags(self.conn))

    def test_shape_table_stored(self):
        self.ordinary()
        self.run_classify()
        rows = {b: (m, u, n) for b, m, u, n in self.conn.execute(
            "SELECT age_band, median_ratio, used_ratio, videos_used FROM shape "
            "WHERE computed_on=? AND format='long'", (TODAY,))}
        self.assertEqual(len(rows), 30)                                # bands 0 (0-6 h) .. 29 (day 28)
        self.assertAlmostEqual(rows[2][0], 0.1, places=2)              # 12 h: 100 / 1,000
        self.assertAlmostEqual(rows[3][0], 0.3, places=2)              # 36 h
        self.assertAlmostEqual(rows[4][0], 0.5, places=2)              # 60 h
        self.assertEqual(rows[4][2], 12)
        self.assertAlmostEqual(rows[0][1], 0.1, places=2)              # no data: nearest band's value
        self.assertAlmostEqual(rows[29][1], 0.5, places=2)
        used = [rows[b][1] for b in range(30)]
        self.assertEqual(used, sorted(used))                           # never falls with age

    def test_too_few_earlier_uploads_no_score(self):
        self.ordinary()
        self.b.channel("rare")
        self.earlier("rare", n=4)
        self.b.video("rare_new", "rare", 60, lambda a: 50_000 * a / 60)
        self.run_classify()
        self.assertEqual(tuple(score(self.conn, "rare_new")), (None, None))
        self.assertNotIn(("rare_new", "trending"), tags(self.conn))

    def test_normal_uses_only_uploads_before_it(self):
        self.b.channel("C1")
        self.earlier("C1", views=1000, start_days=200)                 # 10 older videos: 1,000 each
        self.b.video("mid", "C1", 24 * 150, lambda a: 3000)             # the video scored
        self.earlier("C1", n=5, views=100_000, start_days=100, prefix="later")   # newer hits: ignored
        self.run_classify()
        normal, o = self.conn.execute("SELECT normal, outlier FROM video_scores WHERE video_id='mid'").fetchone()
        self.assertEqual(normal, 1000)
        self.assertAlmostEqual(o, 3.0, places=2)                       # 150 days old: no age shape

    def test_short_compared_only_with_shorts(self):
        b = self.b
        b.channel("mixed")
        self.earlier("mixed", views=100_000, fmt="short", prefix="ms")
        self.earlier("mixed", views=1_000, prefix="ml")
        b.video("long_hit", "mixed", 24 * 40, lambda a: 3000 * a / (24 * 40))
        b.video("short_ok", "mixed", 24 * 40, lambda a: 150_000 * a / (24 * 40), fmt="short")
        self.run_classify()
        t = tags(self.conn)
        self.assertEqual(t[("long_hit", "rising")][0], "prev10")
        self.assertAlmostEqual(t[("long_hit", "rising")][1], 3.0, places=1)
        self.assertNotIn(("short_ok", "rising"), t)                    # 1.5x of the Shorts' normal
        self.assertAlmostEqual(score(self.conn, "short_ok")[0], 1.5, places=1)

    def test_rising_needs_still_gaining(self):
        b = self.b
        b.channel("C1")
        self.earlier("C1", views=1000, start_days=100)
        # Both 40 days old with 5,000 views (5x): one still gaining 20% a week, one flat.
        b.video("going", "C1", 24 * 40, lambda a: 4000 + 1000 * max(0, a / 24 - 33) / 7)   # +1,000 this week
        b.video("flat", "C1", 24 * 41, lambda a: min(5000, 5000 * a / (24 * 30)))          # done at day 30
        self.run_classify()
        t = tags(self.conn)
        self.assertIn(("going", "rising"), t)
        self.assertNotIn(("flat", "rising"), t)
        self.assertGreaterEqual(score(self.conn, "flat")[0], 2.0)      # the score alone passes

    def test_noise_floor(self):
        self.ordinary()
        self.b.channel("tiny")
        self.earlier("tiny", views=20)
        self.b.video("tiny_hit", "tiny", 60, lambda a: 80 * a / 60)    # 8x the expected 10 ... but 80 views
        self.run_classify()
        self.assertNotIn(("tiny_hit", "trending"), tags(self.conn))
        self.assertAlmostEqual(score(self.conn, "tiny_hit")[0], 8.0, places=1)

    def test_trending_needs_1000_views_and_a_gain(self):
        self.ordinary()
        self.b.channel("C1")
        self.earlier("C1", views=400)
        self.b.video("small", "C1", 60, lambda a: 999 * a / 60)          # 5x the expected 200, but 999 views
        self.b.video("enough", "C1", 61, lambda a: 1100 * a / 60)
        self.b.video("stuck", "C1", 62, lambda a: 5000)                  # gained 0 in the last 24 h
        self.b.video("fresh", "C1", 63, lambda a: 5000, days_tracked=1)  # 24 h gain unknown: stays
        self.run_classify()
        self.assertEqual({v for v, t in tags(self.conn) if t == "trending"}, {"enough", "fresh"})
        self.assertGreaterEqual(score(self.conn, "stuck")[0], 2.0)

    def test_never_divides_by_almost_zero(self):
        self.ordinary()
        self.b.channel("dead")
        self.earlier("dead", views=0)
        self.b.video("dead_new", "dead", 60, lambda a: 300 * a / 60)
        self.run_classify()
        o, = self.conn.execute("SELECT outlier FROM video_scores WHERE video_id='dead_new'").fetchone()
        self.assertAlmostEqual(o, 300 / self.settings["outlier"]["min_expected"], places=1)

    def test_live_stream_skipped(self):
        b = self.b
        b.channel("C1")
        self.earlier("C1")
        b.video("stream", "C1", 30, per_day(50_000), live="live")
        b.video("soon", "C1", 2, lambda a: 0, live="upcoming")
        self.run_classify()
        self.assertIsNone(score(self.conn, "stream"))
        self.assertIsNone(score(self.conn, "soon"))

    # -- evergreen ----------------------------------------------------------------

    def quiet_channel(self):
        """12 old videos gaining 100/day: no recent uploads, so the yardstick is 3x that (300/day)."""
        self.b.channel("quiet")
        for i in range(12):
            self.b.video(f"old{i}", "quiet", 24 * (200 + 10 * i), per_day(100, base=50_000))

    def test_evergreen_with_no_recent_uploads(self):
        self.quiet_channel()
        self.b.video("classic", "quiet", 24 * 300, per_day(1000, base=50_000))   # 1,000/day
        self.run_classify()
        t = tags(self.conn)
        basis, ratio = t[("classic", "evergreen")]
        self.assertEqual(basis, "old_catalogue")
        self.assertAlmostEqual(ratio, 7000 / (3 * 700), places=2)
        self.assertNotIn(("old0", "evergreen"), t)
        x7, = self.conn.execute("SELECT x7 FROM video_scores WHERE video_id='old0'").fetchone()
        self.assertAlmostEqual(x7, 700 / 2100, places=2)

    def test_evergreen_needs_3x(self):
        self.quiet_channel()
        self.b.video("ok", "quiet", 24 * 300, per_day(800, base=50_000))   # 5,600 / 2,100 = 2.7x
        self.run_classify()
        self.assertNotIn(("ok", "evergreen"), tags(self.conn))

    def test_strong_evergreen(self):
        self.quiet_channel()
        self.b.video("classic", "quiet", 24 * 300, per_day(1000, base=50_000), days_tracked=29)
        self.run_classify()
        self.assertIn(("classic", "strong_evergreen"), tags(self.conn))
        self.assertEqual(tuple(self.conn.execute(
            "SELECT d7, k7, d28, k28 FROM video_scores WHERE video_id='classic'").fetchone()),
            (7, 7, 27, 27))   # 28 gains of its own; the yardstick's oldest day is unknown (peers: 27)

    def test_good_only_lately_is_not_strong(self):
        # 100/day until 10 days ago, then 1,000/day: evergreen this week, beat only 10 of 27 days.
        self.quiet_channel()
        self.b.video("late", "quiet", 24 * 300,
                     lambda a: 50_000 + 100 * a / 24 if a < 24 * 290 else 50_000 + 100 * 290 + 1000 * (a / 24 - 290))
        self.run_classify()
        t = tags(self.conn)
        self.assertIn(("late", "evergreen"), t)
        self.assertNotIn(("late", "strong_evergreen"), t)
        self.assertEqual(tuple(self.conn.execute(
            "SELECT d7, d28 FROM video_scores WHERE video_id='late'").fetchone()), (7, 10))

    def test_too_few_known_days_is_not_strong(self):
        self.quiet_channel()
        self.b.video("young_data", "quiet", 24 * 300, per_day(1000, base=50_000), days_tracked=15)
        self.run_classify()
        t = tags(self.conn)
        self.assertIn(("young_data", "evergreen"), t)
        self.assertNotIn(("young_data", "strong_evergreen"), t)

    def test_one_spike_day_is_not_evergreen(self):
        # Same weekly total as a steady winner, but all of it on one day: beat 1 of 7 days.
        self.quiet_channel()
        def spike(a):
            v = 50_000 + 100 * a / 24
            return v + 6_000 if a >= 24 * 300 - 12 else v          # +6,000 on the latest day
        self.b.video("spike", "quiet", 24 * 300, spike)
        self.run_classify()
        self.assertNotIn(("spike", "evergreen"), tags(self.conn))
        x7, d7 = self.conn.execute("SELECT x7, d7 FROM video_scores WHERE video_id='spike'").fetchone()
        self.assertGreaterEqual(x7, 3.0)                              # the weekly ratio alone passes
        self.assertEqual(d7, 1)

    def test_missed_run_is_unknown_not_failed(self):
        self.quiet_channel()
        self.b.video("classic", "quiet", 24 * 300, per_day(1000, base=50_000))
        self.conn.execute("DELETE FROM video_snapshots WHERE snap_time LIKE '2026-12-17%'")
        self.run_classify()
        d7, k7 = self.conn.execute("SELECT d7, k7 FROM video_scores WHERE video_id='classic'").fetchone()
        self.assertEqual((d7, k7), (5, 5))                           # 2 days unknown, 5 beaten
        self.assertIn(("classic", "evergreen"), tags(self.conn))

    def test_yardstick_never_below_10_a_day(self):
        # New uploads gain nothing; an old video gaining 100 a day reads 700 / 70 = 10x, not 700 / 0.
        b = self.b
        b.channel("Q")
        for i in range(6):
            b.video(f"q{i}", "Q", 24 * (10 + 5 * i), lambda a: 300)
        b.video("gem", "Q", 24 * 300, per_day(100, base=5000))
        self.run_classify()
        x7, d7 = self.conn.execute("SELECT x7, d7 FROM video_scores WHERE video_id='gem'").fetchone()
        self.assertAlmostEqual(x7, 10.0, places=1)
        self.assertEqual(d7, 7)                                       # 100 a day beats the 10-a-day floor
        self.assertIn(("gem", "evergreen"), tags(self.conn))

    # -- movers -------------------------------------------------------------------

    def test_movers_windows(self):
        b = self.b
        b.channel("C1")
        for i in range(6):                                            # recent uploads: 1,000/day
            b.video(f"r{i}", "C1", 24 * (10 + 5 * i), per_day(1000))
        b.video("oldie", "C1", 24 * 400, per_day(4000, base=90_000))  # old video: 4,000/day
        b.video("fresh", "C1", 10, lambda a: 500 * a)                 # 10 h old: 5,000 since upload
        self.run_classify()
        row = lambda v: self.conn.execute(
            "SELECT m1, share, xr, g2, g3, g7, g14, g28, x7, x2 FROM video_scores WHERE video_id=?", (v,)).fetchone()
        m1, share, xr, g2, g3, g7, g14, g28, x7, x2 = row("oldie")
        self.assertEqual((m1, g2, g3, g7, g14, g28), (4000, 8000, 12000, 28000, 56000, 112000))
        self.assertAlmostEqual(share, 4000 / 15000, places=3)        # 6,000 + 4,000 + 5,000
        self.assertAlmostEqual(xr, 4.0, places=2)                    # 4,000 vs new uploads' median 1,000
        self.assertAlmostEqual(x7, 4.0, places=2)
        self.assertAlmostEqual(x2, 4.0, places=2)
        self.assertIsNone(row("fresh")[0])                            # under 24 h old: Trending only
        self.assertAlmostEqual(row("r0")[2], 1.0, places=2)           # a new upload vs the other new ones
        self.assertIsNone(row("r0")[6])                               # 10 days old: no 14-day gain yet

    # -- runs ---------------------------------------------------------------------

    def test_rerun_same_day_replaces(self):
        self.test_trending_vs_ten_before_with_shape()
        first = self.conn.execute("SELECT COUNT(*) FROM video_scores").fetchone()[0]
        n_shape = self.conn.execute("SELECT COUNT(*) FROM shape").fetchone()[0]
        self.run_classify()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM video_scores").fetchone()[0], first)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM shape").fetchone()[0], n_shape)
        self.assertEqual(len(tags(self.conn)), 1)

    def test_warm_up_needs_history(self):
        b = self.b
        b.channel("C1")
        b.video("new3d", "C1", 72 + 6, per_day(5000), days_tracked=1)   # no 24 h-ago snapshot
        b.video("old", "C1", 24 * 400, per_day(5000), days_tracked=3)   # no 7-day-ago snapshot
        self.run_classify()
        # A row exists (for the site) but with no gains and no score yet.
        self.assertEqual(tuple(self.conn.execute(
            "SELECT outlier, g1 FROM video_scores WHERE video_id='new3d'").fetchone()), (None, None))
        self.assertEqual(tuple(self.conn.execute(
            "SELECT g7, x7 FROM video_scores WHERE video_id='old'").fetchone()), (None, None))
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


class HelperTests(unittest.TestCase):
    def test_age_bands(self):
        self.assertEqual([classify.age_band(h) for h in (1, 6, 11, 12, 23, 24, 47, 48, 24 * 27 + 1)],
                         [0, 1, 1, 2, 2, 3, 3, 4, 29])

    def test_monotone(self):
        for x, want in zip(classify.monotone([(0.1, 1), (0.5, 1), (0.3, 1), (0.9, 1)]), [0.1, 0.4, 0.4, 0.9]):
            self.assertAlmostEqual(x, want)
        for x in classify.monotone([(0.6, 3), (0.2, 1)]):                          # weighted
            self.assertAlmostEqual(x, 0.5)

    def test_gain_is_scaled_to_24h(self):
        t0 = NOW
        series = [(t0 - timedelta(hours=30), 0), (t0, 3000)]   # 3,000 in 30 h
        self.assertAlmostEqual(classify.gain(series, 1, 24, classify.WIN_24H), 2400)
        self.assertIsNone(classify.gain([(t0 - timedelta(hours=40), 0), (t0, 1)], 1, 24,
                                        classify.WIN_24H))


if __name__ == "__main__":
    unittest.main()
