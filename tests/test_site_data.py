"""Phase 4 tests: build_site_data.py turns classified data into the site JSON.

Run:  python -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import build_site_data  # noqa: E402
import classify  # noqa: E402
import db  # noqa: E402
from fetch import load_settings  # noqa: E402
from test_classify import NOW, TODAY, Builder, per_day  # noqa: E402


def demo_db(path: Path):
    """A small world: a trending video, a rising long video, a strong-evergreen classic."""
    conn = db.connect(path)
    b = Builder(conn)
    b.channel("C1", niche="YouTube strategy", subs=100_000)
    conn.execute("UPDATE channels SET name='Alpha', language='English', country='US' WHERE channel_id='C1'")
    for i in range(10):
        b.video(f"p{i}", "C1", 24 * (11 + i) + 6, per_day(100))
    b.video("hot", "C1", 60, lambda a: 300 if a < 24 else (1000 if a < 48 else 6000))
    b.channel("C2", niche="AI content creation", subs=50_000)
    conn.execute("UPDATE channels SET name='beta', language='Hindi' WHERE channel_id='C2'")
    for i in range(12):
        b.video(f"old{i}", "C2", 24 * (200 + 10 * i), per_day(100, base=50_000))
    b.video("classic", "C2", 24 * 300, per_day(1000, base=50_000))
    for d in ("2026-12-13", "2026-12-06"):
        conn.execute("INSERT INTO video_tags (video_id, tag_date, tag) VALUES ('classic', ?, 'evergreen')", (d,))
        conn.execute("INSERT INTO video_scores (video_id, score_date, outlier) VALUES ('classic', ?, 2.5)", (d,))
    conn.execute("UPDATE videos SET title = 'Title ' || video_id, has_paid_promotion = (video_id='hot')")
    conn.execute("INSERT INTO runs (started_at, finished_at, quota_used) VALUES (?, ?, 1770)",
                 ("2026-12-20T00:30:00Z", "2026-12-20T00:40:00Z"))
    conn.commit()
    settings = load_settings()
    classify.classify(conn, settings, now=NOW)
    return conn, settings


def load(out: Path, name: str):
    data = json.loads((out / name).read_text(encoding="utf-8"))
    return data if "cols" not in data else [dict(zip(data["cols"], r)) for r in data["rows"]]


class SiteDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.conn, settings = demo_db(tmp / "d.sqlite")
        self.out = tmp / "site_data"
        self.result = build_site_data.build(self.conn, settings, self.out)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_files_written(self):
        for name in ("meta.json", "channels.json", "trending.json", "rising.json", "evergreen.json",
                     "strong_evergreen.json", "all_videos.json"):
            self.assertTrue((self.out / name).exists(), name)

    def test_meta(self):
        meta = load(self.out, "meta.json")
        self.assertEqual(meta["score_date"], TODAY)
        self.assertEqual(meta["quota_used"], 1770)
        self.assertEqual(meta["data_as_of"], "2026-12-20T06:10:00+05:30")
        self.assertEqual(meta["counts"]["trending"], 1)
        self.assertEqual(meta["counts"]["strong_evergreen"], 1)
        self.assertEqual(meta["thresholds"]["evergreen"], 1.0)

    def test_channel_index_and_order(self):
        channels = load(self.out, "channels.json")
        self.assertEqual([c["name"] for c in channels], ["Alpha", "beta"])  # case-insensitive
        rows = {r["id"]: r for r in load(self.out, "all_videos.json")}
        self.assertEqual(channels[rows["hot"]["c"]]["id"], "C1")
        self.assertEqual(channels[rows["classic"]["c"]]["id"], "C2")
        alpha = channels[0]
        self.assertEqual((alpha["subs"], alpha["T"], alpha["P"]), (100_000, 1, 1))

    def test_all_videos_codes(self):
        rows = {r["id"]: r for r in load(self.out, "all_videos.json")}
        self.assertEqual(len(rows), 10 + 1 + 12 + 1)
        self.assertEqual((rows["hot"]["tag"], rows["hot"]["b"], rows["hot"]["f"]), ("T", "c", "L"))
        self.assertEqual(rows["classic"]["tag"], "S")       # strong beats evergreen
        self.assertEqual(rows["classic"]["b"], "o")
        self.assertIsNotNone(rows["classic"]["v"])
        self.assertIsNone(rows["old0"]["tag"])

    def test_tag_lists(self):
        trending = load(self.out, "trending.json")
        self.assertEqual([r["id"] for r in trending], ["hot"])
        self.assertAlmostEqual(trending[0]["o"], 50.0, places=0)
        self.assertEqual(trending[0]["gain"], 5000)
        strong = load(self.out, "strong_evergreen.json")
        self.assertEqual([r["id"] for r in strong], ["classic"])
        self.assertEqual(strong[0]["weeks"], 3)                 # today, -7, -14
        self.assertEqual(strong[0]["w"][1:3], [2.5, 2.5])
        self.assertIsNone(strong[0]["w"][3])

    def test_promoted(self):
        promoted = load(self.out, "promoted.json")
        self.assertEqual([r["id"] for r in promoted], ["hot"])        # has_paid_promotion only
        self.assertEqual(promoted[0]["tag"], "T")
        self.assertEqual(load(self.out, "meta.json")["counts"]["promoted"], 1)

    def test_detail_files(self):
        files = sorted(p.stem for p in (self.out / "videos").glob("*.json"))
        self.assertEqual(files, ["classic", "hot"])                   # tagged or promoted only
        d = json.loads((self.out / "videos" / "classic.json").read_text(encoding="utf-8"))
        self.assertEqual(len(d["s"]), 28)                             # the 28-day series
        self.assertEqual(d["tag"], "S")
        self.assertFalse(d["paid"])
        times = [p[0] for p in d["s"]]
        self.assertEqual(times, sorted(times))
        self.assertNotIn("description", d)                            # never published

    def test_stale_detail_files_removed(self):
        (self.out / "videos" / "old_video.json").write_text("{}", encoding="utf-8")
        build_site_data.build(self.conn, load_settings(), self.out)
        self.assertFalse((self.out / "videos" / "old_video.json").exists())

    def test_rebuild_is_stable(self):
        first = (self.out / "all_videos.json").read_text(encoding="utf-8")
        build_site_data.build(self.conn, load_settings(), self.out)
        self.assertEqual((self.out / "all_videos.json").read_text(encoding="utf-8"), first)


if __name__ == "__main__":
    unittest.main()
