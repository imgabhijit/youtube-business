"""Channelytics tests: per-channel views gained, content stats, promotions and the About text.

Run:  python -m unittest discover -s tests -v
"""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import build_site_data  # noqa: E402
import channelytics  # noqa: E402
import db  # noqa: E402
import fetch  # noqa: E402
import links  # noqa: E402
from test_site_data import demo_db  # noqa: E402
from youtube import YouTube  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()


def rows(*descs, paid=False):
    """analyse() input, one video per description, newest last."""
    return [(f"v{i}", cid, "Alpha Creator", "alphatv", text, 1000 * (i + 1), int(T0) + i * 86400, paid,
             f"Title {i}") for i, (cid, text) in enumerate(descs)]


class ViewsGainedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.conn, settings = demo_db(tmp / "d.sqlite")
        self.out = tmp / "site_data"
        build_site_data.build(self.conn, settings, self.out)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def channel(self, cid):
        return json.loads((self.out / "channels" / f"{cid}.json").read_text(encoding="utf-8"))

    def test_window_sums(self):
        # C1: ten videos gaining 100 a day, and "hot" (60 h old: all of its views are new).
        d = self.channel("C1")
        self.assertEqual(d["views"]["1"], {"g": 6000, "prev": 1700, "wait": None})
        self.assertEqual(d["views"]["7"]["g"], 10 * 700 + 6000)
        # 28 days of snapshots: the day-28 baseline is missing, one more day is needed.
        self.assertEqual(d["views"]["28"], {"g": None, "prev": None, "wait": 1})

    def test_per_video_gains_and_channels_json(self):
        d = self.channel("C1")
        vids = {r[0]: dict(zip(d["videos"]["cols"], r)) for r in d["videos"]["rows"]}
        self.assertEqual((vids["p0"]["d1"], vids["p0"]["d7"]), (100, 700))
        self.assertEqual(vids["hot"]["d7"], 6000)
        ch = json.loads((self.out / "channels.json").read_text(encoding="utf-8"))
        row = dict(zip(ch["cols"], ch["rows"][0]))
        self.assertEqual((row["id"], row["v1"], row["v7"], row["v28"]), ("C1", 6000, 13000, None))

    def test_content(self):
        d = self.channel("C1")
        self.assertEqual((d["content"]["long"], d["content"]["short"]), (11, 0))
        self.assertEqual(d["content"]["gap"], 1.0)
        self.assertEqual(len(d["months"]), 24)
        self.assertEqual(sum(m[1] for m in d["months"]), 11)

    def test_wait_without_snapshots(self):
        w = channelytics.windows([], {}, {}, IST)
        self.assertEqual(w[7], {"wait": 7, "now": None, "prev": None})


class PromotionTests(unittest.TestCase):
    def groups(self, *descs, paid=False):
        res = links.analyse(rows(*descs, paid=paid))
        return channelytics.channel_links(res)["C1"], res

    def test_coupon_merged_into_brand(self):
        g, _ = self.groups(
            ("C1", "This video is sponsored by Riverside: https://riverside.fm/alpha\nUse code ALPHA20 for 20% off"),
            ("C1", "Thanks to Riverside for sponsoring! https://riverside.fm/alpha\nUse code ALPHA30 for 30% off"))
        promos = channelytics.promotions(g)
        river = [p for p in promos if p["bf"] == "riverside"]
        self.assertEqual(len(river), 1)
        self.assertEqual(river[0]["type"], "sponsor")
        self.assertEqual(sorted(river[0]["codes"]), ["ALPHA20", "ALPHA30"])
        self.assertFalse([p for p in promos if p["type"] == "coupon"])

    def test_loose_coupon_kept(self):
        g, _ = self.groups(("C1", "Use code SAVE15 at checkout for 15% off"))
        promos = channelytics.promotions(g)
        self.assertEqual([(p["type"], p["codes"]) for p in promos], [("coupon", ["SAVE15"])])

    def test_sponsor_short_links_one_row_each(self):
        g, _ = self.groups(
            ("C1", "This video is sponsored by Acme: https://bit.ly/acme-alpha"),
            ("C1", "This video is sponsored by Zeta: https://bit.ly/zeta-alpha"), paid=True)
        labels = sorted(p["label"] for p in channelytics.promotions(g) if p["type"] == "sponsor")
        self.assertEqual(labels, ["bit.ly/acme-alpha", "bit.ly/zeta-alpha"])

    def test_rows_point_at_videos_and_share_lines(self):
        g, _ = self.groups(*[("C1", "My course: https://alphaacademy.com") for _ in range(4)])
        promos = channelytics.promotions(g)
        texts = []
        row_of = {f"v{i}": 3 - i for i in range(4)}       # newest first, as in the file
        out = channelytics.promo_rows(promos, row_of, texts)
        r = dict(zip(channelytics.PROMO_COLS, out[0]))
        self.assertEqual((r["type"], r["n"], r["vids"]), ("own", 4, [0, 1, 2, 3]))
        self.assertEqual(len(texts), 1)                      # the same line, stored once
        self.assertEqual(r["li"], [0, 0, 0, 0])

    def test_standing_links(self):
        g, res = self.groups(*[("C1", "Follow me https://instagram.com/alphatv\nhttps://alphaacademy.com")
                               for _ in range(4)])
        links_out = channelytics.standing_links(g, res["chan_desc"]["C1"])
        self.assertEqual({r[5] for r in links_out}, {"people", "own"})
        self.assertTrue(all(r[4] == 1.0 for r in links_out))


class AboutTests(unittest.TestCase):
    def test_migration_adds_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite"
            conn = sqlite3.connect(path)
            conn.executescript("""CREATE TABLE channels (channel_id TEXT PRIMARY KEY, name TEXT);
                                  PRAGMA user_version = 2;""")
            conn.close()
            conn = db.connect(path)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(channels)")}
            self.assertTrue({"description", "published_at"} <= cols)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            conn.close()

    def test_refresh_stores_about_and_runs_when_missing(self):
        class FakeYT(YouTube):
            def __init__(self):
                super().__init__("fake-key", workers=1)
                self.calls = 0

            def get(self, endpoint, params):
                self._charge()
                self.calls += 1
                return {"items": [{"id": "UC1", "snippet": {"description": "About me", "publishedAt": "2016-01-02T00:00:00Z"},
                                   "statistics": {"subscriberCount": "10", "videoCount": "2", "viewCount": "99"}}]}

        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "t.sqlite")
            conn.execute("INSERT INTO channels (channel_id, name) VALUES ('UC1', 'One')")
            settings = {**fetch.load_settings()}
            today = fetch.local_date(settings)
            conn.execute("INSERT INTO channel_snapshots (channel_id, snap_date) VALUES ('UC1', ?)", (today,))
            conn.commit()
            yt = FakeYT()
            # Stats are fresh today, but the About text is missing: refresh anyway.
            self.assertEqual(fetch.refresh_channel_stats(conn, yt, settings), 1)
            self.assertEqual(tuple(conn.execute("SELECT description, published_at FROM channels").fetchone()),
                             ("About me", "2016-01-02T00:00:00Z"))
            # Now it is there: skipped until tomorrow.
            self.assertEqual(fetch.refresh_channel_stats(conn, yt, settings), 0)
            self.assertEqual(yt.calls, 1)
            conn.close()


if __name__ == "__main__":
    unittest.main()
