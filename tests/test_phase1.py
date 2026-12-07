"""Phase 1 tests: parsing, schema, backfill and resume, with a fake API (no quota used).

Run:  python -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import db  # noqa: E402
import fetch  # noqa: E402
import youtube as yt_mod  # noqa: E402
from youtube import QuotaStop, YouTube  # noqa: E402

SETTINGS = {"short_max_seconds": 180, "timezone": "Asia/Kolkata", "channel_refresh_days": 7}


class FakeYouTube(YouTube):
    """Serves playlists and videos from memory; still counts quota per request."""

    def __init__(self, playlists, videos, quota_stop_at=9000, missing=()):
        super().__init__("fake-key", quota_stop_at=quota_stop_at, workers=4)
        self.playlists = playlists  # playlist_id -> list of video ids
        self.video_items = videos   # video_id -> item
        self.missing = set(missing)

    def get(self, endpoint, params):
        self._charge()
        if endpoint == "playlistItems":
            ids = self.playlists[params["playlistId"]]
            start = int(params.get("pageToken") or 0)
            page = ids[start:start + 50]
            nxt = str(start + 50) if start + 50 < len(ids) else None
            data = {"items": [{"contentDetails": {"videoId": v,
                                                  "videoPublishedAt": "2025-01-01T00:00:00Z"}}
                              for v in page]}
            if nxt:
                data["nextPageToken"] = nxt
            return data
        if endpoint == "videos":
            ids = params["id"].split(",")
            return {"items": [self.video_items[v] for v in ids if v not in self.missing]}
        raise AssertionError(endpoint)


def video_item(vid, duration="PT10M", views="100", paid=False, desc="", live="none"):
    return {
        "id": vid,
        "snippet": {"title": f"Title {vid}", "publishedAt": "2025-01-01T00:00:00Z",
                    "description": desc, "liveBroadcastContent": live,
                    "thumbnails": {"medium": {"url": f"https://i.ytimg.com/{vid}.jpg"}}},
        "contentDetails": {"duration": duration},
        "statistics": {"viewCount": views, "likeCount": "5", "commentCount": "1"},
        "paidProductPlacementDetails": {"hasPaidProductPlacement": paid},
    }


def make_db(tmp, channels):
    conn = db.connect(Path(tmp) / "test.sqlite")
    for cid in channels:
        conn.execute("INSERT INTO channels (channel_id, name, uploads_playlist_id) VALUES (?,?,?)",
                     (cid, cid, "UU" + cid[2:]))
    conn.commit()
    return conn


class ParsingTests(unittest.TestCase):
    def test_duration(self):
        self.assertEqual(yt_mod.parse_duration("PT1H2M3S"), 3723)
        self.assertEqual(yt_mod.parse_duration("PT45S"), 45)
        self.assertEqual(yt_mod.parse_duration("P1DT1S"), 86401)
        self.assertEqual(yt_mod.parse_duration("P0D"), 0)
        self.assertEqual(yt_mod.parse_duration(None), 0)

    def test_format(self):
        self.assertEqual(yt_mod.video_format(180), "short")
        self.assertEqual(yt_mod.video_format(181), "long")
        self.assertEqual(yt_mod.video_format(0), "long")  # live/unknown is not a Short

    def test_live_state(self):
        self.assertEqual(yt_mod.live_state({"snippet": {"liveBroadcastContent": "upcoming"}}), "upcoming")
        self.assertEqual(yt_mod.live_state({"snippet": {"liveBroadcastContent": "none"},
                                            "liveStreamingDetails": {"actualEndTime": "x"}}), "ended")
        self.assertEqual(yt_mod.live_state({"snippet": {}}), "none")

    def test_first_link(self):
        d = "Join here: https://WWW.Skool.com/abc?ref=yt. Also http://x.com"
        self.assertEqual(yt_mod.first_link(d), ("https://WWW.Skool.com/abc?ref=yt", "skool.com"))
        self.assertEqual(yt_mod.first_link("(see https://bit.ly/xyz)"),
                         ("https://bit.ly/xyz", "bit.ly"))
        self.assertEqual(yt_mod.first_link("no links"), (None, None))


class SchemaTests(unittest.TestCase):
    def test_tables_and_indexes(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "x.sqlite")
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
            for t in ("channels", "channel_snapshots", "videos", "video_snapshots",
                      "video_scores", "video_tags", "backfill_state", "runs",
                      "idx_videos_channel_published"):
                self.assertIn(t, names)
            conn.close()
            db.connect(Path(tmp) / "x.sqlite").close()  # reopening is safe


class BackfillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # Channel A: 120 videos (3 pages). Channel B: 30 videos (1 page). One Short, one gone.
        self.playlists = {
            "UUaaaaaaaaaaaaaaaaaaaaaa": [f"a{i:03d}" for i in range(120)],
            "UUbbbbbbbbbbbbbbbbbbbbbb": [f"b{i:03d}" for i in range(30)],
        }
        self.videos = {v: video_item(v) for ids in self.playlists.values() for v in ids}
        self.videos["b000"] = video_item("b000", duration="PT59S", paid=True,
                                         desc="Sponsor: https://www.example.com/x")
        self.conn = make_db(self.tmp.name, ["UCaaaaaaaaaaaaaaaaaaaaaa", "UCbbbbbbbbbbbbbbbbbbbbbb"])

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def q(self, sql):
        return self.conn.execute(sql).fetchone()[0]

    def test_full_backfill(self):
        yt = FakeYouTube(self.playlists, self.videos, missing={"a005"})
        fetch.backfill_playlists(self.conn, yt)
        fetch.fetch_new_video_details(self.conn, yt, SETTINGS)
        self.assertEqual(self.q("SELECT COUNT(*) FROM videos"), 149)  # a005 removed
        self.assertEqual(self.q("SELECT COUNT(*) FROM video_snapshots"), 149)
        self.assertEqual(self.q("SELECT COUNT(*) FROM backfill_state WHERE done=1"), 2)
        # 3 + 1 playlist pages, then 150 ids in 3 videos.list calls
        self.assertEqual(yt.units, 4 + 3)
        row = self.conn.execute("SELECT * FROM videos WHERE video_id='b000'").fetchone()
        self.assertEqual((row["format"], row["has_paid_promotion"], row["first_link_domain"]),
                         ("short", 1, "example.com"))
        self.assertEqual(self.q("SELECT format FROM videos WHERE video_id='a001'"), "long")

    def test_resume_after_quota_stop(self):
        yt = FakeYouTube(self.playlists, self.videos, quota_stop_at=2)
        with self.assertRaises(QuotaStop):
            fetch.backfill_playlists(self.conn, yt)
        self.assertLess(self.q("SELECT COUNT(*) FROM backfill_state WHERE done=1"), 2)
        partial = self.q("SELECT COUNT(*) FROM videos")
        self.assertGreater(partial, 0)

        yt2 = FakeYouTube(self.playlists, self.videos)  # next run
        fetch.backfill_playlists(self.conn, yt2)
        fetch.fetch_new_video_details(self.conn, yt2, SETTINGS)
        self.assertEqual(self.q("SELECT COUNT(*) FROM videos"), 150)
        self.assertEqual(self.q("SELECT COUNT(*) FROM backfill_state WHERE done=1"), 2)
        # The two pages read in run 1 are not read again.
        self.assertEqual(yt.units + yt2.units, 4 + 3)

    def test_rerun_costs_nothing(self):
        yt = FakeYouTube(self.playlists, self.videos)
        fetch.backfill_playlists(self.conn, yt)
        fetch.fetch_new_video_details(self.conn, yt, SETTINGS)
        yt2 = FakeYouTube(self.playlists, self.videos)
        fetch.backfill_playlists(self.conn, yt2)
        fetch.fetch_new_video_details(self.conn, yt2, SETTINGS)
        self.assertEqual(yt2.units, 0)


class DescriptionStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.playlists = {"UUaaaaaaaaaaaaaaaaaaaaaa": ["p1", "n1"]}
        self.videos = {
            "p1": video_item("p1", paid=True, desc="Sponsor https://www.brand.com/a " * 20),
            "n1": video_item("n1", paid=False, desc="My course: https://stan.store/me " * 20),
        }
        self.conn = make_db(self.tmp.name, ["UCaaaaaaaaaaaaaaaaaaaaaa"])

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def run_backfill(self, mode):
        yt = FakeYouTube(self.playlists, self.videos)
        fetch.backfill_playlists(self.conn, yt)
        fetch.fetch_new_video_details(self.conn, yt, {**SETTINGS, "description_storage": mode})

    def row(self, vid):
        return self.conn.execute("SELECT * FROM videos WHERE video_id=?", (vid,)).fetchone()

    def test_roundtrip_and_smaller(self):
        text = "Grow on YouTube https://example.com " * 50
        blob = db.pack_text(text)
        self.assertEqual(db.unpack_text(blob), text)
        self.assertLess(len(blob), len(text) / 3)
        self.assertIsNone(db.pack_text(""))
        self.assertEqual(db.unpack_text("plain old text"), "plain old text")

    def test_mode_all(self):
        self.run_backfill("all")
        for vid in ("p1", "n1"):
            self.assertEqual(db.unpack_text(self.row(vid)["description"]),
                             self.videos[vid]["snippet"]["description"])

    def test_mode_promoted(self):
        self.run_backfill("promoted")
        self.assertIsNotNone(self.row("p1")["description"])
        n1 = self.row("n1")
        self.assertIsNone(n1["description"])
        # First link and hash are kept for every video.
        self.assertEqual(n1["first_link_domain"], "stan.store")
        self.assertIsNotNone(n1["description_hash"])

    def test_switch_all_to_promoted(self):
        self.run_backfill("all")
        fetch.apply_description_storage(self.conn, {**SETTINGS, "description_storage": "promoted"})
        self.assertIsNone(self.row("n1")["description"])
        self.assertIsNotNone(self.row("p1")["description"])

    def test_changed_description_is_rewritten(self):
        self.run_backfill("all")
        item = video_item("n1", desc="New text https://new.example.org")
        fetch.store_video(self.conn, item, "2026-01-02T00:00:00Z", SETTINGS)
        r = self.row("n1")
        self.assertEqual(db.unpack_text(r["description"]), "New text https://new.example.org")
        self.assertEqual(r["first_link_domain"], "new.example.org")

    def test_bad_setting_rejected(self):
        with self.assertRaises(SystemExit):
            fetch.keep_full_description(False, {"description_storage": "some"})

    def test_migration_from_v1(self):
        path = Path(self.tmp.name) / "old.sqlite"
        import sqlite3
        old = sqlite3.connect(path)
        old.executescript(db.SCHEMA)
        old.execute("INSERT INTO channels (channel_id) VALUES ('UCx')")
        old.execute("INSERT INTO videos (video_id, channel_id, description) "
                    "VALUES ('v', 'UCx', 'plain text')")
        old.execute("PRAGMA user_version = 1")
        old.commit()
        old.close()
        conn = db.connect(path)
        raw = conn.execute("SELECT description FROM videos").fetchone()[0]
        self.assertIsInstance(raw, bytes)
        self.assertEqual(db.unpack_text(raw), "plain text")
        conn.close()


class QuotaGuardTests(unittest.TestCase):
    def test_guard_stops_requests(self):
        yt = FakeYouTube({"UUx": ["v1"]}, {"v1": video_item("v1")}, quota_stop_at=1)
        yt.playlist_page("UUx")
        with self.assertRaises(QuotaStop):
            yt.playlist_page("UUx")
        self.assertEqual(yt.units, 1)


if __name__ == "__main__":
    unittest.main()
