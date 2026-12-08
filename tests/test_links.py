"""Phase 4c tests: description links are extracted, typed and published.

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
import db  # noqa: E402
import links  # noqa: E402
from test_site_data import demo_db, load  # noqa: E402


def one(line, name="Alpha Creator", handle="alphatv"):
    found = links.extract(line, name, handle)
    return found[0]


class ExtractTests(unittest.TestCase):
    def test_sponsor_words(self):
        l = one("This video is sponsored by Hostinger: https://hostinger.com/alpha")
        self.assertEqual((l.type, l.host), ("sponsor", "hostinger.com"))
        self.assertEqual(one("Use code ALPHA for 20% off https://brand.com/x").type, "sponsor")

    def test_affiliate(self):
        self.assertEqual(one("Camera https://amzn.to/3abc").type, "affiliate")
        self.assertTrue(one("Camera https://amzn.to/3abc").short)
        self.assertEqual(one("https://www.amazon.com/dp/B01?tag=alpha-20").type, "affiliate")
        self.assertEqual(one("Try it https://tool.io/?via=alpha").type, "affiliate")

    def test_own_booking(self):
        self.assertEqual(one("Join https://www.skool.com/alpha").type, "own")
        self.assertEqual(one("My course: https://learn.example.com").type, "own")
        self.assertEqual(one("Website https://alphacreator.com").type, "own")     # channel's name
        self.assertEqual(one("https://calendly.com/alpha/30min").type, "booking")
        self.assertEqual(one("Book a call: https://example.org/apply").type, "booking")

    def test_short_links_are_typed_by_their_words(self):
        l = one("https://bit.ly/3xyz")
        self.assertEqual((l.type, l.short), ("short", True))
        l = one("Thanks to Notion for sponsoring! https://bit.ly/notion-a")
        self.assertEqual((l.type, l.short), ("sponsor", True))
        l = one("Instagram: https://bit.ly/alpha-ig")
        self.assertEqual((l.type, l.short), ("people", True))

    def test_sponsor_named_elsewhere_beats_affiliate_tracking(self):
        # Think Media: the link has ?via= and the sponsor line is a separate paragraph.
        desc = ("Mics for podcasting. Check out OpusClip ➡️ https://www.opus.pro/?via=thinkmedia\n\n"
                "Free class: http://ThinkMasterclass.com\n\n"
                "This video is sponsored by @opusclip. Some product links are affiliate links.\n\n"
                "Samson Q2U ➡️ https://geni.us/qBVAd")
        found = {l.url: l for l in links.extract(desc, "Think Media", "thinkmedia")}
        opus = found["https://www.opus.pro/?via=thinkmedia"]
        self.assertEqual(opus.type, "sponsor")
        self.assertIn("opusclip", opus.why)
        self.assertIn("affiliate tracking", opus.why)
        self.assertEqual(found["https://geni.us/qBVAd"].type, "affiliate")     # gear stays affiliate

    def test_sponsor_matched_by_host_or_line(self):
        desc = "Thanks to Notion for sponsoring!\n\nTry it free https://bit.ly/try-n0\n\nhttps://notion.so/x?ref=a"
        found = links.extract(desc, "A", "a")
        self.assertEqual([l.type for l in found], ["short", "sponsor"])   # short link line names nothing
        desc = "Today's video is brought to you by Opus Clip.\n\nOpus Clip: https://bit.ly/oc1"
        self.assertEqual(links.extract(desc, "A", "a")[0].type, "sponsor")    # its line names it

    def test_no_sponsor_name_no_change(self):
        for desc in ("This video is not sponsored by anyone.\n\nhttps://tool.io/?via=alpha",
                     "Sponsored by the community!\n\nhttps://tool.io/?via=alpha"):
            self.assertEqual(links.extract(desc, "A", "a")[0].type, "affiliate", desc)

    def test_youtube_groups(self):
        cases = {"https://youtu.be/abcdefghijk": "youtube:videos",
                 "https://youtube.com/shorts/abcdefghijk": "youtube:shorts",
                 "https://youtube.com/live/abcdefghijk": "youtube:live",
                 "https://youtube.com/playlist?list=PL1": "youtube:playlists",
                 "https://youtube.com/@thinkmedia": "youtube:channels",
                 "https://youtube.com/subscription_center?add_user=x": "youtube:other"}
        for url, group in cases.items():
            self.assertEqual(one(url).extra["group"], group, url)
        self.assertEqual(one("https://youtube.com/subscription_center?add_user=x").key, "yt:o:subscription_center")

    def test_coupons(self):
        def codes(desc):
            return [(l.url, l.extra["brand"], l.extra["offer"]) for l in links.extract(desc, "A", "a")
                    if l.type == "coupon"]
        self.assertEqual(codes("Use code kate20 for 20% off https://salesamurai.io/237"),
                         [("KATE20", "salesamurai.io", "20% off")])
        # The code's own line has no link: the next line in the paragraph gives the brand.
        self.assertEqual(codes("Get 15% off with code ALI15\nhttps://huel.com/ali"), [("ALI15", "huel.com", "15% off")])
        # An affiliate network's subdomain is the brand.
        self.assertEqual(codes("Try Kittl (use code HAYES for 25% off): https://kittl.pxf.io/x")[0][1], "kittl")
        # A short link: the sponsor the description names is the brand.
        self.assertEqual(codes("Sponsored by Notion.\n\nUse code NOTION10 https://bit.ly/n")[0][1], "Notion")
        # Programming talk and filler words are not codes.
        for desc in ("Source code: https://github.com/a/b", "Get my VS Code setup https://x.com",
                     "Promo code cannot be used with PayPal", "Use code below for a discount"):
            self.assertEqual(codes(desc), [], desc)

    def test_heading_gives_context(self):
        found = links.extract("SPONSORS:\nhttps://brand.com\n\nhttps://other.org", "A", "a")
        self.assertEqual([l.type for l in found], ["sponsor", "other"])     # blank line ends it
        self.assertEqual(found[0].heading, "SPONSORS:")

    def test_youtube_and_people_keys(self):
        self.assertEqual(one("https://youtu.be/abcdefghijk").key, "yt:v:abcdefghijk")
        self.assertEqual(one("https://www.youtube.com/watch?v=abcdefghijk&t=3").key, "yt:v:abcdefghijk")
        self.assertEqual(one("https://youtube.com/shorts/abcdefghijk").key, "yt:v:abcdefghijk")
        self.assertEqual(one("https://youtube.com/playlist?list=PL123").key, "yt:p:PL123")
        self.assertEqual(one("https://instagram.com/Some.Body/").key, "s:instagram:some.body")
        self.assertEqual(one("https://twitter.com/bob").key, "s:x:bob")       # twitter = x
        self.assertEqual(one("https://linkedin.com/in/jane-doe").key, "s:linkedin:jane-doe")

    def test_mentions_not_emails(self):
        found = links.extract("Thanks @JaneDoe and mail me at me@example.com", "A", "a")
        self.assertEqual([(l.type, l.url) for l in found],
                         [("people", "@janedoe"), ("email", "mailto:me@example.com")])

    def test_emails(self):
        found = links.extract("For business inquiries: Alpha.Biz@gmail.com\n"
                              "Or hello [at] beta-site [dot] com, nate (at) gowallaby.com\n"
                              "Bluesky (AT) protocol. Logo: img@2x.png", "Alpha", "alpha")
        self.assertEqual([l.label for l in found],
                         ["alpha.biz@gmail.com", "hello@beta-site.com", "nate@gowallaby.com"])
        self.assertTrue(found[0].extra["biz"])
        self.assertEqual(links.emails_in("mail yolissa@yolissahair.comthanks or me@x.company"),
                         ["yolissa@yolissahair.com", "me@x.company"])
        self.assertFalse(found[1].extra["biz"])

    def test_email_own_or_other(self):
        res = links.analyse([(f"v{i}", "C1", "Alpha Creator", "alphatv",
                              "Business: alphacreator@gmail.com\nGuest: sam@guestco.com" if i == 0
                              else "Business: alphacreator@gmail.com", 10, i, False, "t") for i in range(2)])
        subs = {k[1]: g["sub"] for k, g in res["occ"].items() if k[0] == "email"}
        self.assertEqual(subs, {"email:alphacreator@gmail.com": "self,biz", "email:sam@guestco.com": "other"})

    def test_whatsapp_numbers(self):
        found = links.extract("WhatsApp: +91 98765 43210\nhttps://wa.me/919212309998\n"
                              "https://api.whatsapp.com/send?phone=918888877777&text=hi\n"
                              "Call 98765 43210 for nothing", "A", "a")
        self.assertEqual([l.key for l in found], ["s:whatsapp:contacts:919876543210",
                                                  "s:whatsapp:contacts:919212309998",
                                                  "s:whatsapp:contacts:918888877777"])

    def test_order_trailing_punctuation_and_duplicates(self):
        found = links.extract("See (https://a.com/x). And https://b.com/y, then https://a.com/x", "A", "a")
        self.assertEqual([(l.pos, l.url) for l in found], [(1, "https://a.com/x"), (2, "https://b.com/y")])


def rows(*descs):
    """analyse() input: (vid, cid, name, handle, text, views, pub, paid, title)."""
    return [(f"v{i}", cid, "Alpha", "alphatv", text, 100, i, 0, f"T{i}")
            for i, (cid, text) in enumerate(descs)]


class AnalyseTests(unittest.TestCase):
    def test_standing_other_link_becomes_own(self):
        res = links.analyse(rows(*[("C1", "https://lonely-site.net") for _ in range(4)]))
        g = res["occ"][("other", "lonely-site.net", "C1", "https://lonely-site.net")]
        self.assertEqual(g["type"], "own")

    def test_hero_video_and_people(self):
        hero = "Watch next https://youtu.be/HEROHEROHER"
        res = links.analyse(rows(("C1", hero + "\nhttps://instagram.com/alphatv"),
                                 ("C1", hero + "\nhttps://instagram.com/guestperson"),
                                 ("C1", hero), ("C1", "nothing")))
        occ = res["occ"]
        self.assertEqual(occ[("youtube", "yt:v:HEROHEROHER", "C1", "https://youtu.be/HEROHEROHER")]["sub"], "hero")
        self.assertEqual(occ[("people", "s:instagram:alphatv", "C1", "https://instagram.com/alphatv")]["sub"], "self")
        self.assertEqual(occ[("people", "s:instagram:guestperson", "C1",
                              "https://instagram.com/guestperson")]["sub"], "other")

    def test_people_groups(self):
        cases = {"https://instagram.com/patflynn": ("s:instagram:patflynn", "instagram:profiles"),
                 "https://www.instagram.com/reel/AbC/": ("s:instagram:posts:abc", "instagram:posts"),
                 "https://x.com/bob/status/1": ("s:x:bob", "x:profiles"),
                 "https://facebook.com/groups/fans": ("s:facebook:groups:fans", "facebook:groups"),
                 "https://linkedin.com/company/acme": ("s:linkedin:companies:acme", "linkedin:companies"),
                 "https://t.me/mychan": ("s:telegram:channels:mychan", "telegram:channels"),
                 "https://chat.whatsapp.com/K1": ("s:whatsapp:groups:k1", "whatsapp:groups"),
                 "https://discord.gg/abc": ("s:discord:servers:abc", "discord:servers"),
                 "https://reddit.com/r/youtubers": ("s:reddit:communities:youtubers", "reddit:communities")}
        for url, want in cases.items():
            l = one(url)
            self.assertEqual((l.key, l.extra["group"]), want, url)
        self.assertEqual(one("Thanks @JaneDoe").extra["group"], "@:mentions")

    def test_period_counts(self):
        day = 86400
        now = 1000 * day
        vids = [(f"v{i}", "C1", "Alpha", "alphatv", "https://tool.io/?via=alpha", 10, now - age * day, 0, "T")
                for i, age in enumerate((5, 60, 200, 800))]
        res = links.analyse(vids)
        with tempfile.TemporaryDirectory() as d:
            def write(folder, name, obj):
                (folder / name).write_text(json.dumps(obj), encoding="utf-8")
                return 1
            links.write_site(res, Path(d), {"C1": 0}, {}, {}, write, now=now)
            items = load(Path(d) / "links", "affiliate.json")
            rows_ = load(Path(d) / "links", "affiliate-0.json")
        self.assertEqual(items[0]["videos"], 4)
        # channel 0, latest, then (videos, views, paid) for all time, 30, 90, 365 days
        self.assertEqual(items[0]["cs"], [[0, now - 5 * day, 4, 40, 0, 1, 10, 0, 2, 20, 0, 3, 30, 0]])
        self.assertEqual(rows_[0]["w"], [[1, 0], [2, 0], [3, 0]])

    def test_promo_words_need_paid_flag(self):
        line = "Music I use (30 DAY FREE TRIAL): https://share.epidemicsound.com/abc"
        vids = [("v1", "C1", "Alpha", "alphatv", line, 10, 1, 0, "T"),       # no paid-promotion flag
                ("v2", "C2", "Beta", "betatv", line, 10, 2, 1, "T"),         # declared paid promotion
                ("v3", "C3", "Gamma", "gammatv",                             # sponsor named in the text
                 "Sponsored by Epidemic Sound.\n\n" + line, 10, 3, 0, "T")]
        occ = links.analyse(vids)["occ"]
        got = {c: (t, g["sub"]) for (t, k, c, u), g in occ.items()}
        self.assertEqual(got["C1"], ("affiliate", "promo"))
        self.assertEqual(got["C2"][0], "sponsor")
        self.assertEqual(got["C3"][0], "sponsor")

    def test_footer_code_link_is_not_the_paid_placement(self):
        line = "Starter kit, DISCOUNT CODE: SAVE10 https://academy.example.com/kit"
        vids = [(f"v{i}", "C1", "Alpha", "alphatv", line, 10, i, 1, "T") for i in range(4)]   # all paid
        g = next(iter(links.analyse(vids)["occ"].values()))
        self.assertEqual((g["type"], g["sub"]), ("affiliate", "standing,promo"))
        self.assertFalse(links.SPONSOR_WORDS.search("Get Better Paid Sponsorships"))

    def test_sponsor_with_affiliate_tracking_is_marked(self):
        r = links.analyse(rows(("c1", "Sponsored by Opus Clip.\n\nhttps://opus.pro/?via=alpha")))
        g = next(g for (t, k, c, u), g in r["occ"].items() if k == "opus.pro")
        self.assertEqual((g["type"], g["sub"]), ("sponsor", "afftrack"))

    def test_best_link_prefers_sponsor(self):
        text = "https://instagram.com/x\nhttps://other.org\nSponsored by https://brand.com"
        res = links.analyse(rows(("C1", text)), {"v0"})
        groups = [(pos, res["occ"][gk]) for pos, gk in res["per_video"]["v0"]]
        self.assertEqual(links.best_link(groups)["host"], "brand.com")


class SiteFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.conn, self.settings = demo_db(tmp / "d.sqlite")
        desc = ("Thanks to Brand for sponsoring: https://bit.ly/brand-a\n"
                "Gear: https://amzn.to/cam\nhttps://bit.ly/mystery\nhttps://instagram.com/alphatv")
        self.conn.execute("UPDATE videos SET description=? WHERE video_id='hot'", (db.pack_text(desc),))
        self.conn.commit()
        self.out = tmp / "site_data"
        build_site_data.build(self.conn, self.settings, self.out)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def bucket_rows(self, tab):
        meta = json.loads((self.out / "links" / f"{tab}.json").read_text(encoding="utf-8"))
        out = []
        for i in range(meta["buckets"]):
            out += load(self.out / "links", f"{tab}-{i}.json")
        return out

    def test_promoted_gets_the_sponsor_link(self):
        p = load(self.out, "promoted.json")[0]
        self.assertEqual((p["link"], p["lt"], p["short"]), ("https://bit.ly/brand-a", "sponsor", 1))

    def test_short_tab_lists_every_short_link_once(self):
        rows_ = self.bucket_rows("short")
        urls = sorted(r["url"] for r in rows_)
        self.assertEqual(urls, ["https://amzn.to/cam", "https://bit.ly/brand-a", "https://bit.ly/mystery"])
        types = {r["url"]: r["type"] for r in rows_}
        self.assertEqual(types["https://bit.ly/brand-a"], "sponsor")
        self.assertEqual(types["https://bit.ly/mystery"], "short")
        items = load(self.out / "links", "short.json")
        self.assertEqual({i["key"]: i["urls"] for i in items}, {"bit.ly": 2, "amzn.to": 1})

    def test_detail_file_lists_links_but_no_description(self):
        d = json.loads((self.out / "videos" / "hot.json").read_text(encoding="utf-8"))
        self.assertEqual([l[1] for l in d["links"]], ["sponsor", "affiliate", "short", "people"])
        self.assertNotIn("description", d)
        self.assertEqual(load(self.out, "meta.json")["links"]["sponsor"], 1)

    def test_stale_link_files_removed(self):
        (self.out / "links" / "sponsor-99.json").write_text("{}", encoding="utf-8")
        build_site_data.build(self.conn, self.settings, self.out)
        self.assertFalse((self.out / "links" / "sponsor-99.json").exists())


if __name__ == "__main__":
    unittest.main()
