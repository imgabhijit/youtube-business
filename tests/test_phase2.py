"""Phase 2 tests: new uploads, daily snapshot, missing -> drop, purge, channel removal.

Run:  python -m unittest discover -s tests -v
"""

import csv
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import fetch  # noqa: E402
from test_phase1 import FakeYouTube, make_db, video_item  # noqa: E402

SETTINGS = {"short_max_seconds": 180, "timezone": "Asia/Kolkata", "channel_refresh_days": 7,
            "snapshot_min_hours": 20, "snapshot_retention_days": 28,
            "drop": {"missing_days": 2}, "description_storage": "all"}
A, B = "UCaaaaaaaaaaaaaaaaaaaaaa", "UCbbbbbbbbbbbbbbbbbbbbbb"
PA, PB = "UU" + A[2:], "UU" + B[2:]


def iso(dt):
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ago(**kw):
    return iso(datetime.now(timezone.utc) - timedelta(**kw))


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = make_db(self.tmp.name, [A, B])
        self.playlists = {PA: [f"a{i}" for i in range(60)], PB: [f"b{i}" for i in range(10)]}
        self.videos = {v: video_item(v) for ids in self.playlists.values() for v in ids}
        yt = FakeYouTube(self.playlists, self.videos)
        fetch.backfill_playlists(self.conn, yt)
        fetch.fetch_new_video_details(self.conn, yt, SETTINGS)
        self.age_last_seen(hours=24)  # pretend the backfill happened yesterday

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def q(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()[0]

    def age_last_seen(self, **kw):
        """Move everything recorded so far back in time (as if a day passed)."""
        t = ago(**kw)
        self.conn.execute("UPDATE videos SET last_seen=?", (t,))
        self.conn.execute("UPDATE OR IGNORE video_snapshots SET snap_time=? "
                          "WHERE snap_time > ?", (t, t))
        self.conn.commit()

    def daily(self, missing=()):
        yt = FakeYouTube(self.playlists, self.videos, missing=missing)
        fetch.check_new_uploads(self.conn, yt)
        fetch.fetch_new_video_details(self.conn, yt, SETTINGS)
        fetch.snapshot_all(self.conn, yt, SETTINGS)
        return yt

    def test_daily_snapshot_cost_and_rows(self):
        yt = self.daily()
        # 2 channels x 1 page for new uploads + 70 videos in 2 videos.list calls
        self.assertEqual(yt.units, 2 + 2)
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots"), 140)  # 2 per video

    def test_same_day_rerun_costs_only_upload_check(self):
        self.daily()
        yt = self.daily()
        self.assertEqual(yt.units, 2)  # snapshots skipped: taken < 20 h ago
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots"), 140)

    def test_new_upload_found_and_snapshotted(self):
        self.playlists[PB].insert(0, "b_new")  # newest first, like YouTube
        self.videos["b_new"] = video_item("b_new", duration="PT30S")
        self.daily()
        self.assertEqual(self.q("SELECT format FROM videos WHERE video_id='b_new'"), "short")
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots WHERE video_id='b_new'"), 1)

    def test_missing_then_back(self):
        self.daily(missing={"a1"})
        self.assertEqual(self.q("SELECT status FROM videos WHERE video_id='a1'"), "gone")
        self.assertEqual(self.q("SELECT missing_days FROM videos WHERE video_id='a1'"), 1)
        self.age_last_seen(hours=24)
        self.daily()
        self.assertEqual(self.q("SELECT status FROM videos WHERE video_id='a1'"), "active")
        self.assertEqual(self.q("SELECT missing_days FROM videos WHERE video_id='a1'"), 0)

    def test_dropped_after_two_missing_days(self):
        self.daily(missing={"a1"})
        self.age_last_seen(hours=24)
        self.daily(missing={"a1"})
        self.assertEqual(self.q("SELECT COUNT(*) FROM videos WHERE video_id='a1'"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots WHERE video_id='a1'"), 0)

    def test_purge(self):
        old, recent = ago(days=29), ago(days=27)
        self.conn.executemany("INSERT INTO video_snapshots VALUES (?,?,1,1,1)",
                              [("a2", old), ("a2", recent)])
        today = datetime.fromisoformat(fetch.local_date(SETTINGS)).date()
        for d in (29, 27):
            day = (today - timedelta(days=d)).isoformat()
            self.conn.execute("INSERT INTO video_scores (video_id, score_date) VALUES ('a2', ?)", (day,))
            self.conn.execute("INSERT INTO video_tags (video_id, tag_date, tag) VALUES ('a2', ?, 'x')", (day,))
            self.conn.execute("INSERT INTO channel_snapshots (channel_id, snap_date) VALUES (?, ?)", (A, day))
        self.conn.commit()
        fetch.purge(self.conn, SETTINGS)
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots WHERE snap_time=?", old), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots WHERE snap_time=?", recent), 1)
        for table in ("video_scores", "video_tags", "channel_snapshots"):
            self.assertEqual(self.q(f"SELECT COUNT(*) FROM {table}"), 1, table)

    def test_channel_removed_from_csv(self):
        path = Path(self.tmp.name) / "channels.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["name", "handle", "channel_id", "uploads_playlist_id", "niche",
                        "language", "country", "url"])
            w.writerow(["A", "a", A, PA, "n", "English", "US", ""])
        with mock.patch.object(fetch, "CSV_PATH", path):
            fetch.sync_channels(self.conn)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT channel_id FROM channels WHERE active=1")], [A])
        # Its stored data is kept, and it is not fetched any more.
        self.assertEqual(self.q("SELECT COUNT(*) FROM videos WHERE channel_id=?", B), 10)
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots WHERE video_id LIKE 'b%'"), 10)
        yt = self.daily()
        self.assertEqual(yt.units, 1 + 2)          # channel A only: upload check + 60 videos
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots WHERE video_id LIKE 'b%'"), 10)

    def test_niches_status_and_blocked(self):
        path = Path(self.tmp.name) / "channels.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["name", "handle", "channel_id", "uploads_playlist_id", "niche", "niche_also",
                        "language", "country", "status", "url"])
            w.writerow(["A", "a", A, PA, "ads", "ai", "English", "US", "inactive", ""])
            w.writerow(["B", "b", B, PB, "ai", "", "English", "US", "", ""])
        with mock.patch.object(fetch, "CSV_PATH", path):
            self.assertEqual(fetch.sync_channels(self.conn), 2)
            links = {tuple(r) for r in self.conn.execute("SELECT * FROM channel_niches")}
            self.assertEqual(links, {(A, "ads", 1), (A, "ai", 0), (B, "ai", 1)})
            self.assertEqual(self.q("SELECT status FROM channels WHERE channel_id=?", A), "inactive")
            self.assertEqual(self.q("SELECT status FROM channels WHERE channel_id=?", B), "active")
            (Path(self.tmp.name) / "blocked_channels.csv").write_text(f"channel_id,name\n{B},B\n", encoding="utf-8")
            self.assertEqual(fetch.sync_channels(self.conn), 1)
            self.assertEqual(self.q("SELECT active FROM channels WHERE channel_id=?", B), 0)

    def test_empty_csv_refused(self):
        path = Path(self.tmp.name) / "empty.csv"
        path.write_text("name,handle,channel_id\n", encoding="utf-8")
        with mock.patch.object(fetch, "CSV_PATH", path), self.assertRaises(SystemExit):
            fetch.sync_channels(self.conn)
        self.assertEqual(self.q("SELECT COUNT(*) FROM channels"), 2)

    def test_health(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        self.conn.execute("INSERT INTO runs (started_at, quota_used, quota_stopped) VALUES ('x', 5, 0)")
        self.assertEqual(fetch.health(self.conn, now), [])            # every video snapshotted
        self.conn.execute("INSERT INTO runs (started_at, quota_used, quota_stopped, notes) "
                          "VALUES ('y', 9000, 1, 'quotaExceeded')")
        self.conn.execute("DELETE FROM video_snapshots WHERE video_id IN "
                          "(SELECT video_id FROM videos LIMIT 10)")
        problems = fetch.health(self.conn, now)
        self.assertEqual(len(problems), 2)
        self.assertIn("quota guard", problems[0])
        self.assertIn("10 of 70 videos", problems[1])


if __name__ == "__main__":
    unittest.main()
