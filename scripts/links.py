"""Description link analysis (Phase 4c, roadmap section 17).

Pulls every link and @mention out of each stored description and sorts it into
one type, using the URL and the line of text it sits on. Short links are never
followed: a short link gets its type from the words around it ("use code",
"my course" ...) and keeps a `short` marker; with no such words it stays type
"short".

Types:
    sponsor    "sponsored by", "use code", "% off", sponsor tracking parameters
    affiliate  amzn.to, ?tag= / ?ref= / ?via=, affiliate networks, "affiliate link"
    own        the creator's own product: stan.store, gumroad, skool, "my course" ...
    booking    calendly, typeform, "book a call", "free training", "webinar"
    short      a short link with nothing around it saying what it is
    youtube    links to videos, playlists and channels (hero videos)
    people     social profiles and @mentions (the creator's own, or someone else's),
               and WhatsApp numbers (wa.me links, or a number on a line saying WhatsApp)
    email      email addresses in the text, also written "name [at] site [dot] com"
               (the creator's own, or someone else's; marked when the line is about
               business inquiries)
    other      anything unmatched

How often a link repeats inside one channel matters: a link in most of a
channel's descriptions is part of its footer ("standing"), one in a few videos
is about that video. Standing YouTube video links are the channel's hero videos;
standing social profiles are the creator's own.
"""

from __future__ import annotations

import re
import json
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

TYPES = ["sponsor", "affiliate", "own", "booking", "short", "youtube", "people", "other", "coupon", "email"]

# Emails in plain text: name@site.com, and the hidden forms "name [at] site [dot] com",
# "name (at) site.com". URLs are removed from the line first (?email= parameters).
EMAIL_RE = re.compile(r"(?<![\w.+-])([A-Za-z0-9][A-Za-z0-9._%+-]{0,63})@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24})\b")
EMAIL_HIDDEN_RE = re.compile(
    r"(?<![\w.+-])([A-Za-z0-9][A-Za-z0-9._%+-]{0,63})\s*[\[({<]\s*at\s*[\])}>]\s*"
    r"([A-Za-z0-9-]+(?:(?:\s*[\[({<]\s*dot\s*[\])}>]\s*|\.)[A-Za-z0-9-]+)*"
    r"(?:\s*[\[({<]\s*dot\s*[\])}>]\s*|\.)[A-Za-z]{2,24})\b", re.I)
EMAIL_BIZ = re.compile(r"business|inquir|enquir|collab|sponsor|partner|brand|booking|press|media kit|"
                       r"work with|advertis|promotion|deals?\b|management|manager|agent", re.I)
WA_WORDS = re.compile(r"whats\s?app|\bwa\b", re.I)
PHONE_RE = re.compile(r"(?<![\w+])\+?\d[\d ().-]{8,17}\d(?!\w)")

URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.I)
TRAIL = ".,;:!?)]}>'\"*"
MENTION_RE = re.compile(r"(?<![\w@./-])@([A-Za-z0-9][A-Za-z0-9_.]{2,29})(?![\w@])")

SHORT_HOSTS = {
    "bit.ly", "bitly.com", "tinyurl.com", "geni.us", "linktr.ee", "t.co", "ow.ly", "buff.ly",
    "rebrand.ly", "cutt.ly", "shorturl.at", "is.gd", "rb.gy", "tiny.cc", "lnkd.in", "dub.sh",
    "dub.co", "short.gy", "shor.by", "s.id", "t.ly", "v.gd", "bl.ink", "hubs.la", "hubs.ly",
    "amzn.to", "amzn.eu", "a.co", "goo.gl", "go.magik.ly", "kit.co", "msft.it", "trib.al", "snip.ly",
    "lnk.to", "fanlink.to", "smarturl.it", "linkin.bio", "bio.link", "beacons.ai", "campsite.bio",
}
SOCIAL_HOSTS = {
    "instagram.com": "instagram", "instagr.am": "instagram", "x.com": "x", "twitter.com": "x",
    "tiktok.com": "tiktok", "facebook.com": "facebook", "fb.com": "facebook", "fb.me": "facebook",
    "linkedin.com": "linkedin", "threads.net": "threads", "threads.com": "threads",
    "t.me": "telegram", "telegram.me": "telegram", "wa.me": "whatsapp", "whatsapp.com": "whatsapp",
    "chat.whatsapp.com": "whatsapp", "discord.gg": "discord", "discord.com": "discord",
    "snapchat.com": "snapchat", "pinterest.com": "pinterest", "twitch.tv": "twitch",
    "reddit.com": "reddit", "bsky.app": "bluesky", "medium.com": "medium", "substack.com": "substack",
}
OWN_HOSTS = {
    "stan.store", "gumroad.com", "kajabi.com", "mykajabi.com", "skool.com", "teachable.com",
    "thinkific.com", "podia.com", "patreon.com", "ko-fi.com", "buymeacoffee.com", "payhip.com",
    "lemonsqueezy.com", "whop.com", "circle.so", "convertkit.com", "kit.com", "beehiiv.com",
    "systeme.io", "teespring.com", "spring.com", "fourthwall.com", "myshopify.com", "graphy.com",
    "cosmofeed.com", "topmate.io", "superprofile.bio", "tagmango.com", "exlyapp.com", "instamojo.com",
    "join.skool.com",
}
BOOKING_HOSTS = {
    "calendly.com", "cal.com", "typeform.com", "forms.gle", "tally.so", "jotform.com",
    "savvycal.com", "tidycal.com", "zcal.co", "hubspot.com/meetings", "youcanbook.me",
    "acuityscheduling.com", "zoom.us", "lu.ma", "eventbrite.com", "airtable.com",
}
AFFILIATE_HOSTS = {
    "amzn.to", "amzn.eu", "a.co", "impact.com", "partnerstack.com", "shareasale.com", "awin1.com",
    "pxf.io", "sjv.io", "prf.hn", "go.skimresources.com", "hop.clickbank.net", "rstyle.me",
    "shopmy.us", "liketk.it", "howl.me", "geni.us", "kit.co", "click.linksynergy.com",
    "tkqlhce.com", "anrdoezrs.net", "dpbolvw.net", "jdoqocy.com", "kqzyfj.com", "avantlink.com",
    "refersion.com", "tapfiliate.com", "rewardful.com", "firstpromoter.com", "fpr.io",
    "earnkaro.com", "ekaro.in", "fkrt.it", "wsli.nk", "linksredirect.com",
}
AFFILIATE_QUERY = {"tag", "ref", "via", "aff", "affiliate", "aff_id", "affid", "affiliate_id",
                   "irclickid", "fpr", "referral", "ref_id", "refid", "a_aid", "sscid", "fp_ref",
                   "affiliate_code", "ref_code", "referral_code", "partner_id", "via_id"}
AFFILIATE_PATH = re.compile(r"/(aff|affiliate|affiliates|ref|refer|referral|partner|partners|go|recommends|invite)/", re.I)
SPONSOR_UTM = {"influencer", "influencers", "sponsor", "sponsored", "sponsorship", "paid",
               "creator", "creators", "partner", "partnership", "youtube_sponsor", "paidsocial"}

SPONSOR_WORDS = re.compile(
    r"\bsponsor(?:ed|s|ing)?\b|brought to you by|partnered with|in partnership with|paid partnership|"
    r"thanks? (?:to )?\S+(?: \S+){0,3} for (?:supporting|partnering|sponsoring)|today'?s video is", re.I)
PROMO_WORDS = re.compile(
    r"use (?:my |the )?(?:code|coupon)|promo ?code|discount code|coupon|\bcode\s*[:\"']|"
    r"\d+\s?% off|\boff your\b|free trial|\bextra \d+|exclusive (?:offer|deal|discount)|"
    r"\bclaim\b|\bspecial offer\b|first month free|get \d+", re.I)
AFFILIATE_WORDS = re.compile(
    r"affiliate|commission|i (?:may|might|will) earn|earn a small|referral link|at no (?:extra )?cost to you|"
    r"\bgear\b|\bmy (?:setup|kit|camera|mic|microphone|equipment)|tools? i use|what i use|recommended (?:tools|gear|products)", re.I)
OWN_WORDS = re.compile(
    r"\bmy (?:course|courses|community|program|programme|academy|newsletter|book|books|template|templates|"
    r"ebook|e-book|masterclass|bootcamp|store|shop|merch|agency|app|saas|software|product|products|"
    r"membership|cohort|workshop|guide|playbook|notion|prompt|prompts|toolkit|website|podcast|company|startup|studio)\b|"
    r"\bour (?:course|community|program|academy|agency|app|software|product|newsletter|templates?)\b|"
    r"join (?:my|our|the) |\benrol|\bwaitlist|\bnewsletter|\bsubscribe to (?:my|our)|\bmerch\b|"
    r"free (?:guide|ebook|e-book|template|templates|download|resources?|checklist|cheat ?sheet|community)|"
    r"\bdownload (?:my|the|our) |\bget (?:my|our) ", re.I)
BOOKING_WORDS = re.compile(
    r"book a (?:call|meeting|consult|session|demo|slot|free)|schedule a (?:call|meeting)|"
    r"free (?:training|consultation|consult|strategy|audit|call|class|masterclass|webinar)|webinar|"
    r"apply (?:now|here|to work)|work with (?:me|us)|hire (?:me|us)|discovery call|"
    r"business inquir|for (?:business|collab|brand) (?:inquiries|enquiries|deals)|consulting|coaching call|1[:-]1|one[- ]on[- ]one", re.I)

SOCIAL_WORDS = [
    ("instagram", re.compile(r"\binsta(?:gram)?\b|\big\s*[:\-]", re.I)),
    ("x", re.compile(r"\btwitter\b|(?:^|[\s|•·])x\s*[:\-]|\btweet", re.I)),
    ("linkedin", re.compile(r"linked\s?in", re.I)),
    ("facebook", re.compile(r"\bfacebook\b|\bfb\s*[:\-]", re.I)),
    ("tiktok", re.compile(r"tik\s?tok", re.I)),
    ("threads", re.compile(r"\bthreads\b", re.I)),
    ("telegram", re.compile(r"\btelegram\b", re.I)),
    ("discord", re.compile(r"\bdiscord\b", re.I)),
    ("whatsapp", re.compile(r"whats\s?app", re.I)),
    ("snapchat", re.compile(r"snapchat", re.I)),
    ("pinterest", re.compile(r"pinterest", re.I)),
]

YT_HOSTS = {"youtube.com", "youtu.be", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"}
LINE_MAX = 220


@dataclass
class Link:
    pos: int                 # 1-based order in the description (links and mentions together)
    url: str                 # as written, trailing punctuation removed; for mentions "@name"
    host: str                # lower-case host without www. ("@" for a mention)
    key: str                 # grouping key: host, host/handle, yt:v:<id>, @name ...
    label: str               # what the list shows for the key
    type: str
    short: bool = False
    why: str = ""            # the rule that decided the type
    line: str = ""
    heading: str = ""
    extra: dict = field(default_factory=dict)


def clean_url(u: str) -> str:
    while u and u[-1] in TRAIL:
        if u[-1] == ")" and u.count("(") >= u.count(")"):
            break
        u = u[:-1]
    return u


def host_of(u: str) -> str:
    try:
        h = (urlsplit(u).hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def _in(host: str, hosts) -> str | None:
    """The entry of `hosts` that `host` is or is a subdomain of."""
    parts = host.split(".")
    for i in range(len(parts) - 1):
        h = ".".join(parts[i:])
        if h in hosts:
            return h
    return None


def youtube_key(u: str, host: str) -> tuple[str, str]:
    sp = urlsplit(u)
    q = parse_qs(sp.query)
    path = sp.path.strip("/")
    if host == "youtu.be" and path:
        vid = path.split("/")[0][:11]
        return f"yt:v:{vid}", f"Video {vid} (not tracked)"
    if "v" in q:
        return f"yt:v:{q['v'][0][:11]}", f"Video {q['v'][0][:11]} (not tracked)"
    seg = path.split("/")
    if seg and seg[0] in ("shorts", "live", "embed") and len(seg) > 1:
        return f"yt:v:{seg[1][:11]}", f"Video {seg[1][:11]} (not tracked)"
    if "list" in q:
        return f"yt:p:{q['list'][0]}", f"Playlist {q['list'][0]}"
    if seg and seg[0].startswith("@"):
        return f"yt:c:{seg[0].lower()}", seg[0]
    if seg and seg[0] in ("channel", "c", "user") and len(seg) > 1:
        return f"yt:c:{seg[1].lower()}", seg[1]
    page = (seg[0].lower() if seg and seg[0] else "home")[:40]
    return f"yt:o:{page}", f"youtube.com/{page}"


_POST_SEG = {"p", "reel", "reels", "tv", "status", "watch", "video", "videos", "share", "posts", "post",
             "feed", "pulse", "story.php", "permalink.php", "photo", "photo.php", "photos", "comments", "s"}
_SKIP_SEG = {"hashtag", "explore", "intent", "i", "home", "sharer", "sharer.php", "search", "events",
             "dialog", "login", "signup", "settings", "about", "help", "legal"}


def youtube_kind(u: str, host: str, key: str) -> str:
    """videos, shorts, live, playlists, channels or other: the YouTube tab's groups."""
    seg = [x for x in urlsplit(u).path.split("/") if x]
    s0 = seg[0].lower() if seg else ""
    if key.startswith("yt:v:"):
        return "shorts" if s0 == "shorts" else "live" if s0 == "live" else "videos"
    if key.startswith("yt:p:"):
        return "playlists"
    if key.startswith("yt:c:"):
        return "channels"
    return "other"


def social_key(u: str, host: str, net: str) -> tuple[str, str, str]:
    """(key, label, kind) for a social link.

    kind groups the Social tab: profiles, posts, groups, channels, companies,
    communities, servers, newsletters, contacts, other. Profiles keep the key
    s:<net>:<handle>; other kinds add the kind: s:facebook:group:<id>.
    """
    sp = urlsplit(u)
    seg = [x for x in sp.path.split("/") if x]
    s0 = seg[0].lower() if seg else ""
    q = parse_qs(sp.query)

    def item(kind, ident, label=None):
        ident = ident.lstrip("@").lower().rstrip(".")
        if not ident:
            return f"s:{net}:{kind}", f"{net} · {kind} (no name in the link)", kind
        if kind == "profiles":
            return f"s:{net}:{ident}", label or f"{net}/{ident}", kind
        return f"s:{net}:{kind}:{ident}", label or f"{net}/{ident}", kind

    if net == "linkedin":
        if s0 == "in" and len(seg) > 1:
            return item("profiles", seg[1])
        if s0 in ("company", "school", "showcase") and len(seg) > 1:
            return item("companies", seg[1], f"linkedin/company/{seg[1].lower()}")
        if s0 == "groups" and len(seg) > 1:
            return item("groups", seg[1], f"linkedin/groups/{seg[1].lower()}")
        if s0 == "newsletters" and len(seg) > 1:
            return item("newsletters", seg[1])
        if s0 in ("posts", "feed", "pulse") and len(seg) > 1:
            return item("posts", "/".join(seg[1:3]), f"linkedin/{'/'.join(seg[:3])}")
        return item("other", "")
    if net == "whatsapp":
        if host == "chat.whatsapp.com" and seg:
            return item("groups", seg[0], f"whatsapp group {seg[0]}")
        if s0 == "channel" and len(seg) > 1:
            return item("channels", seg[1], f"whatsapp channel {seg[1]}")
        # wa.me/919876543210, api.whatsapp.com/send?phone=919876543210: one item per number.
        num = re.sub(r"\D", "", (q.get("phone") or [s0])[0]) if (q.get("phone") or s0) else ""
        if 8 <= len(num) <= 15:
            return item("contacts", num, f"WhatsApp +{num}")
        return item("contacts", "")
    if net == "telegram":
        if s0.startswith("+") or s0 == "joinchat":
            code = seg[1] if s0 == "joinchat" and len(seg) > 1 else s0.lstrip("+")
            return item("groups", code, f"telegram invite {code}")
        if s0 == "s" and len(seg) > 1:
            return item("channels", seg[1], f"t.me/{seg[1].lower()}")
        return item("channels", s0, f"t.me/{s0}") if s0 else item("other", "")
    if net == "discord":
        code = seg[-1] if host == "discord.gg" and seg else (seg[1] if s0 == "invite" and len(seg) > 1 else "")
        return item("servers", code, f"discord.gg/{code}") if code else item("other", "")
    if net == "reddit":
        if s0 == "r" and len(seg) > 1:
            if len(seg) > 2 and seg[2] == "comments":
                return item("posts", "/".join(seg[1:4]), f"reddit/r/{seg[1]}/comments/{seg[3] if len(seg) > 3 else ''}")
            return item("communities", seg[1], f"reddit/r/{seg[1].lower()}")
        if s0 in ("u", "user") and len(seg) > 1:
            return item("profiles", "u/" + seg[1], f"reddit/u/{seg[1].lower()}")
        return item("other", "")
    if net in ("substack", "medium"):
        name = host.split(".")[0] if host.count(".") >= 2 else s0
        if len(seg) > 1 and seg[0] in ("p",) or (net == "medium" and len(seg) > 1):
            return item("posts", f"{name}/{seg[-1]}", f"{host}/{'/'.join(seg)}")
        return item("newsletters", name, f"{net}/{name.lstrip('@').lower()}")
    if net == "facebook":
        if s0 == "groups" and len(seg) > 1:
            return item("groups", seg[1], f"facebook/groups/{seg[1].lower()}")
        if s0 == "profile.php" and "id" in q:
            return item("profiles", "id" + q["id"][0])
        if s0 == "pages" and len(seg) > 1:
            return item("profiles", seg[1])
        if s0 in _POST_SEG or (len(seg) > 1 and seg[1] in _POST_SEG):
            return item("posts", "/".join(seg[:4]), f"facebook/{'/'.join(seg[:4])}")
    if net == "instagram":
        if s0 in ("p", "reel", "reels", "tv") and len(seg) > 1:
            return item("posts", seg[1], f"instagram/{s0}/{seg[1]}")
        if s0 == "stories" and len(seg) > 1:
            return item("profiles", seg[1])
        if s0 == "channel" and len(seg) > 1:
            return item("channels", seg[1])
    if net == "x" and s0 == "i" and len(seg) > 2 and seg[1] == "communities":
        return item("communities", seg[2], f"x community {seg[2]}")
    if net == "snapchat" and s0 == "add" and len(seg) > 1:
        return item("profiles", seg[1])
    if net == "tiktok" and s0 in ("t", "v") and len(seg) > 1:
        return item("posts", seg[1], f"tiktok/{s0}/{seg[1]}")
    if not s0 or s0 in _SKIP_SEG or s0 in _POST_SEG:
        return item("other", "")
    # x.com/bob/status/1 and tiktok.com/@bob/video/1 belong to bob's profile.
    return item("profiles", seg[0])


def _context_type(text: str) -> tuple[str | None, str]:
    """Type from the words alone (line, then its heading)."""
    if SPONSOR_WORDS.search(text):
        return "sponsor", "sponsor words"
    if AFFILIATE_WORDS.search(text):
        return "affiliate", "affiliate words"
    if BOOKING_WORDS.search(text):
        return "booking", "booking words"
    if OWN_WORDS.search(text):
        return "own", "own-product words"
    if PROMO_WORDS.search(text):
        return "sponsor", "promo-code words"
    return None, ""


def classify_url(u: str, line: str, heading: str, own_tokens: set[str]) -> Link:
    host = host_of(u)
    link = Link(pos=0, url=u, host=host, key=host, label=host, type="other", line=line, heading=heading)
    if not host:
        link.why = "no host"
        return link
    short = _in(host, SHORT_HOSTS)
    link.short = bool(short)

    if _in(host, YT_HOSTS):
        link.type, link.why = "youtube", "youtube link"
        link.key, link.label = youtube_key(u, host)
        link.extra["group"] = "youtube:" + youtube_kind(u, host, link.key)
        return link
    net = SOCIAL_HOSTS.get(_in(host, SOCIAL_HOSTS) or "")
    if net:
        link.key, link.label, kind = social_key(u, host, net)
        link.type, link.why = "people", f"{net} {kind}"
        link.extra["group"] = f"{net}:{kind}"
        return link

    sp = urlsplit(u)
    q = {k.lower(): v for k, v in parse_qs(sp.query).items()}
    path = sp.path or "/"

    if _in(host, OWN_HOSTS):
        link.type, link.why = "own", "creator-product site"
        return link
    if _in(host, BOOKING_HOSTS) or (host.endswith("hubspot.com") and "/meetings" in path):
        link.type, link.why = "booking", "booking site"
        return link
    # A domain that carries the channel's name is the creator's own site.
    base = host.split(".")[-2] if "." in host else host
    if not short and any(len(t) >= 4 and t in base for t in own_tokens):
        link.type, link.why = "own", "channel's own domain"
        return link

    ctx_line, why_line = _context_type(line)
    if ctx_line == "sponsor" and why_line == "sponsor words":
        link.type, link.why = "sponsor", why_line
        return link
    if _in(host, AFFILIATE_HOSTS) or (host.startswith("amazon.") and "tag" in q) \
            or (set(q) & AFFILIATE_QUERY and not short) or AFFILIATE_PATH.search(path + "/"):
        link.type, link.why = "affiliate", "affiliate URL"
        return link
    utm = {v.lower() for k in ("utm_medium", "utm_campaign", "utm_source") for v in q.get(k, [])}
    if ctx_line:
        link.type, link.why = ctx_line, why_line
        return link
    if utm & SPONSOR_UTM:
        link.type, link.why = "sponsor", "sponsor tracking (utm)"
        return link
    if short:
        # "Instagram: bit.ly/xyz" is a social profile behind a short link.
        for net, rx in SOCIAL_WORDS:
            if rx.search(line) and len(URL_RE.findall(line)) == 1:
                tail = (sp.path or "").strip("/")
                link.type, link.why = "people", f"{net} (named next to the short link)"
                link.key, link.label = f"s:{net}:{host}/{tail}".lower(), f"{net} · {host}/{tail}"
                link.extra["group"] = f"{net}:short"
                return link
    ctx_head, why_head = _context_type(heading)
    if ctx_head:
        link.type, link.why = ctx_head, why_head + " (heading)"
        return link
    if short:
        link.type, link.why = "short", "short link, no context"
        return link
    link.why = "unmatched"
    return link


def own_tokens(name: str | None, handle: str | None) -> set[str]:
    toks = set()
    for s in (name or "", handle or ""):
        s = s.lower().lstrip("@")
        flat = re.sub(r"[^a-z0-9]", "", s)
        if len(flat) >= 4:
            toks.add(flat)
        for w in re.split(r"[^a-z0-9]+", s):
            if len(w) >= 6 and w not in {"official", "channel", "academy", "business", "marketing",
                                         "digital", "studio", "studios", "online", "money", "creator",
                                         "creators", "agency", "media", "income", "youtube", "tutorials"}:
                toks.add(w)
    return toks


def _is_heading(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > 70 or URL_RE.search(t):
        return False
    return t.endswith(":") or (t.upper() == t and any(c.isalpha() for c in t)) or \
        bool(re.match(r"^[\W_]*(links?|resources|sponsors?|tools|gear|socials?|connect|follow|"
                      r"timestamps|chapters|products?|courses?|work with|business)\b", t, re.I))


# "This video is sponsored by @opusclip", "brought to you by Opus Clip",
# "thanks to Notion for sponsoring": the sponsor is named anywhere in the
# description, often away from its link.
_NAME = r"@?([A-Za-z0-9][\w&'-]*(?:\.[a-z]{2,6}\b)?(?:[ \t]+[A-Z0-9][\w&'-]*){0,2})"
SPONSOR_NAME_RES = [
    re.compile(r"(?:sponsored|presented) by[ \t]+(?:the (?:folks|team|people) (?:at|from)[ \t]+)?"
               r"(?:(?:our|my|today'?s) (?:friends|sponsor|partner)s?[ \t]+(?:at[ \t]+)?)?" + _NAME, re.I),
    re.compile(r"(?:brought to you by|partnered with|in partnership with|paid partnership with|"
               r"(?:today'?s|this video'?s?|our) (?:sponsor|partner) (?:is|:))[ \t]*"
               r"(?:the (?:folks|team|people) (?:at|from)[ \t]+)?" + _NAME, re.I),
    re.compile(r"thanks?(?: you)? to[ \t]+" + _NAME + r"[ \t]+for (?:sponsoring|partnering|supporting this)", re.I),
]
_NEGATED = re.compile(r"\b(?:not|never|n't|no)\b[^.\n]{0,25}$", re.I)
_NAME_STOP = {"the", "our", "my", "a", "an", "this", "these", "today", "todays", "you", "us", "me", "them",
              "brands", "brand", "companies", "anyone", "anybody", "any", "sponsor", "sponsors", "partner",
              "partners", "and", "with", "who", "which", "links", "link", "top", "some", "all", "many",
              "community", "viewers", "people", "everyone", "members", "patrons", "supporters"}


def sponsor_names(description: str) -> list[tuple[str, str, bool]]:
    """Names the description gives as sponsors: [(as written, flat candidate, line_ok)].

    "Opus Clip" yields "opus" and "opusclip". A first word cut from a longer
    name ("opus", "david" from "David Rock") is matched against link hosts
    only; whole names are also looked for in the link's line.
    """
    text = description or ""
    out: list[tuple[str, str, bool]] = []
    for rx in SPONSOR_NAME_RES:
        for m in rx.finditer(text):
            if _NEGATED.search(text[max(0, m.start() - 40):m.start()]):
                continue                               # "not sponsored by any of them"
            words = m.group(1).rstrip(".'-").split()
            if not words or words[0].lower().strip(".") in _NAME_STOP:
                continue
            for i in range(1, len(words) + 1):
                written = " ".join(words[:i])
                joined = re.sub(r"\.[a-z]{2,6}$", "", "".join(words[:i]).lower())   # hostinger.com
                flat = re.sub(r"[^a-z0-9]", "", joined)
                line_ok = i > 1 or len(words) == 1
                if len(flat) >= 4 and flat not in _NAME_STOP and \
                        not any(o[1] == flat for o in out):
                    out.append((written, flat, line_ok))
    return out


def _sponsor_match(link: Link, names: list[tuple[str, str, bool]]) -> str | None:
    """The sponsor name this link belongs to, from its host or the words on its line."""
    base = ""
    if not link.short and "." in link.host:
        base = re.sub(r"[^a-z0-9]", "", link.host.split(".")[-2])
    flat_line = re.sub(r"[^a-z0-9]", "", URL_RE.sub(" ", link.line).lower())
    if len(base) >= 4:
        hits = [(abs(len(flat) - len(base)), written) for written, flat, _ in names
                if flat.startswith(base) or base.startswith(flat)]
        if hits:
            return min(hits)[1]                  # "Book Bolt" for bookbolt.io, not "Book"
    hits = [(-len(flat), written) for written, flat, line_ok in names if line_ok and flat in flat_line]
    return min(hits)[1] if hits else None


SPONSOR_OVERRIDABLE = {"affiliate", "other", "short", "sponsor"}


def extract(description: str, name: str | None = None, handle: str | None = None) -> list[Link]:
    """Every link and @mention in a description, in order, with its type."""
    tokens = own_tokens(name, handle)
    out: list[Link] = []
    heading = ""
    pos = 0
    seen: set[str] = set()
    for raw in (description or "").splitlines():
        line = raw.strip()
        if not line:
            heading = ""
            continue
        urls = [clean_url(m) for m in URL_RE.findall(line)]
        if not urls and _is_heading(line) and "@" not in line:     # "Business: me@x.com" is no heading
            heading = line[:80]
        ctx = line if len(line) <= LINE_MAX else line[:LINE_MAX] + "…"
        for u in urls:
            if not u or u in seen:
                continue
            seen.add(u)
            pos += 1
            link = classify_url(u, line, heading, tokens)
            link.pos, link.line = pos, ctx
            out.append(link)
        text = URL_RE.sub(" ", line)
        for m in MENTION_RE.finditer(text):
            name_ = m.group(1).rstrip(".").lower()
            key = f"@:{name_}"
            if key in seen or len(name_) < 3:
                continue
            seen.add(key)
            pos += 1
            out.append(Link(pos=pos, url="@" + name_, host="@", key=key, label="@" + name_,
                            type="people", why="@mention", line=ctx, heading=heading,
                            extra={"group": "@:mentions"}))
        for addr in emails_in(text):
            key = f"email:{addr}"
            if key in seen:
                continue
            seen.add(key)
            pos += 1
            biz = bool(EMAIL_BIZ.search(line) or EMAIL_BIZ.search(heading))
            out.append(Link(pos=pos, url="mailto:" + addr, host=addr.split("@")[1], key=key, label=addr,
                            type="email", why="email address" + (", business wording" if biz else ""),
                            line=ctx, heading=heading, extra={"biz": biz}))
        if WA_WORDS.search(line):
            for m in PHONE_RE.finditer(text):
                num = re.sub(r"\D", "", m.group(0))
                key = f"s:whatsapp:contacts:{num}"
                if not 10 <= len(num) <= 15 or key in seen:
                    continue
                seen.add(key)
                pos += 1
                out.append(Link(pos=pos, url=f"https://wa.me/{num}", host="wa.me", key=key,
                                label=f"WhatsApp +{num}", type="people",
                                why="phone number on a line about WhatsApp", line=ctx, heading=heading,
                                extra={"group": "whatsapp:contacts"}))

    # A sponsor named anywhere in the description claims its links, even ones
    # that carry affiliate tracking (?via=, ?ref= ...): a paid sponsor often
    # gives the creator a tracked link too.
    names = sponsor_names(description)
    if names:
        for l in out:
            if l.host == "@" or l.type not in SPONSOR_OVERRIDABLE:
                continue
            who = _sponsor_match(l, names)
            if not who:
                continue
            if l.type == "sponsor" and l.why == "sponsor words":
                continue                      # already said on its own line
            was = l.type
            l.type = "sponsor"
            l.why = f"description says sponsored by {who}"
            if was == "affiliate":
                l.why += " · link has affiliate tracking"
                l.extra["affiliate"] = True

    # Coupon codes, each tied to the brand of the link next to it.
    for c in coupons_in(description, out, names):
        pos += 1
        c.pos = pos
        out.append(c)
    return out


def emails_in(text: str) -> list[str]:
    """Email addresses in a line of text (URLs already removed), lower-case, in order."""
    out = []
    for m in EMAIL_RE.finditer(text):
        out.append(f"{m.group(1)}@{m.group(2)}".lower().rstrip("."))
    for m in EMAIL_HIDDEN_RE.finditer(text):
        dom = re.sub(r"\s*[\[({<]\s*dot\s*[\])}>]\s*", ".", m.group(2), flags=re.I)
        out.append(f"{m.group(1)}@{dom}".lower())
    return [a for a in dict.fromkeys(_fix_tld(a) for a in out)
            if "." in a.split("@")[1] and not a.endswith((".png", ".jpg", ".gif"))]


_COMMON_TLDS = ("com", "net", "org", "info", "co", "io", "in", "me", "biz", "tv", "us", "uk")
_LONG_TLDS = {"company", "academy", "agency", "digital", "network", "marketing", "consulting", "solutions",
              "services", "systems", "community", "business", "finance", "education", "training", "coaching",
              "studio", "media", "online", "website", "photography", "productions", "management", "partners"}


def _fix_tld(addr: str) -> str:
    """"me@site.comthanks" (no space before the next word) -> "me@site.com". A long
    last label that starts with a common TLD is cut back to it."""
    head, _, tld = addr.rpartition(".")
    if len(tld) > 6 and tld not in _LONG_TLDS:
        for t in sorted(_COMMON_TLDS, key=len, reverse=True):
            if tld.startswith(t):
                return f"{head}.{t}"
    return addr


# ---------------------------------------------------------------- coupons

# "use code THINK20", "promo code: SAVE10", "DISCOUNT CODE: BLACKFRIDAY", "coupon ALPHA".
# A bare "code" (programming channels say "source code", "VS Code") needs a word
# saying it is a discount code, or offer words on the same line.
COUPON_RE = re.compile(
    r"(?P<lead>\b(?:promo(?:tional)?|discount|coupon|voucher|referral|offer)\s*code\b|\bcoupon\b|\bvoucher\b|"
    r"\b(?:use|using|with|enter|apply|my|our)\s+(?:the\s+)?(?:code|coupon)\b|(?P<bare>\bcode\b))"
    r"(?:\s+is)?\s*[:=\-–—]?\s*[\"'“‘«(\[]?\s*"
    r"(?P<code>[A-Za-z0-9][A-Za-z0-9_-]{2,24})\b(?![./@]\w)", re.I)
OFFER_RE = re.compile(
    r"\d{1,3}(?:\.\d+)?\s?%\s?(?:off|discount)|(?:\$|₹|€|£|rs\.?\s?)\s?\d[\d,]*(?:\.\d+)?\s?off|"
    r"\d+\s?(?:-\s?)?(?:day|week|month)s?\s(?:free|trial)|first (?:month|week) free|free trial|"
    r"\bextra \d+\s?%?|\bsave \d+\s?%?|\bbogo\b|buy one get one", re.I)
_CODE_STOP = {
    "below", "above", "here", "at", "in", "for", "the", "and", "to", "on", "is", "of", "you", "your", "my", "our",
    "this", "that", "link", "links", "checkout", "check", "will", "get", "gets", "when", "with", "provided",
    "applied", "automatically", "auto", "from", "off", "free", "save", "extra", "mentioned", "snippets", "snippet",
    "review", "examples", "example", "editor", "repo", "repository", "github", "source", "available", "used",
    "required", "needed", "only", "valid", "expires", "now", "today", "it", "a", "an", "or", "by", "as", "be",
    "if", "no", "not", "any", "all", "can", "also", "and", "plus", "into", "upon", "via", "during", "us",
    "dm", "comment", "description", "video", "pinned", "page", "website", "site", "app", "bio", "first", "first-time",
    "new", "new-users", "users", "customers", "discount", "coupon", "promo", "code", "codes", "voucher", "offer",
    "deal", "deals", "percent", "special", "exclusive", "limited", "time", "month", "months", "year", "plan",
    "plans", "annual", "monthly", "subscription", "purchase", "order", "orders", "cart", "sign", "signup",
}


_CODE_STOP |= {"cannot", "can't", "cant", "must", "may", "might", "should", "works", "won't", "doesn't",
               "does", "has", "was", "were", "are", "gives", "saves", "unlocks", "expired", "stack", "stacks"}


def _flat(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _brand_key(link: Link) -> tuple[str, str]:
    """(key, label) for the brand a coupon belongs to, from the link it sits with.

    The key is the site name in letters and digits only ("1of10" for 1of10.com),
    so a code tied to the site and one tied to a sponsor name "1OF10" meet.
    On an affiliate network's subdomain (kittl.pxf.io) the brand is the subdomain.
    """
    parts = link.host.split(".")
    base = ".".join(parts[-2:]) if len(parts) >= 2 else link.host
    if base in AFFILIATE_HOSTS and len(parts) >= 3:
        return _flat(parts[-3]), parts[-3]
    return _flat(parts[-2] if len(parts) >= 2 else link.host), base


def coupons_in(description: str, links_out: list[Link], names: list) -> list[Link]:
    """Coupon codes in a description, each tied to a brand.

    The brand is the link on the code's own line; else the nearest link in the
    same paragraph (the next line first); else the sponsor the description
    names; else unknown. Short links give their host only when nothing better
    is there: a sponsor name beats "bit.ly".
    """
    by_line: dict[int, list[Link]] = {}
    lines = (description or "").splitlines()
    para_of: list[int] = []
    para = 0
    for i, raw in enumerate(lines):
        if not raw.strip():
            para += 1
        para_of.append(para)
    # Map each link back to the line it came from.
    li = 0
    for l in links_out:
        if l.host == "@":
            continue
        while li < len(lines) and l.url not in lines[li]:
            li += 1
        if li >= len(lines):
            break
        by_line.setdefault(li, []).append(l)
    sponsor = names[0][0] if names else ""
    out: list[Link] = []
    seen: set[str] = set()
    heading = ""
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            heading = ""
            continue
        if not URL_RE.search(line) and _is_heading(line):
            heading = line[:80]
        text = URL_RE.sub(" ", line)
        offer_line = OFFER_RE.search(text) or OFFER_RE.search(heading)
        for m in COUPON_RE.finditer(text):
            code = m.group("code")
            if code.lower() in _CODE_STOP or code.isdigit() and len(code) < 4:
                continue
            caps = code.isupper() and any(c.isalpha() for c in code)
            if m.group("bare") and not (offer_line or caps and (m.group("bare") == "CODE" or
                                        re.search(r"discount|coupon|promo|off\b|save", text, re.I))):
                continue
            code = code.upper()
            if code in seen:
                continue
            seen.add(code)
            near = [x for x in by_line.get(i, []) if x.type not in ("people", "youtube")]
            if not near:
                for d in (1, -1, 2, -2, 3, -3):
                    j = i + d
                    if 0 <= j < len(lines) and para_of[j] == para_of[i]:
                        near = [x for x in by_line.get(j, []) if x.type not in ("people", "youtube")]
                        if near:
                            break
            link = near[0] if near else None
            if link is not None and not link.short:
                bkey, blabel = _brand_key(link)
            elif sponsor:
                bkey, blabel = _flat(sponsor), sponsor
            elif link is not None:
                bkey, blabel = _flat(link.host), link.host
            else:
                bkey, blabel = "", "brand unknown"
            offer = offer_line.group(0) if offer_line else ""
            ctx = line if len(line) <= LINE_MAX else line[:LINE_MAX] + "…"
            why = f"code with a {link.type} link" if link is not None else \
                ("code; sponsor named in the description" if sponsor else "code, no link nearby")
            out.append(Link(pos=0, url=code, host=bkey or "?", key=f"coupon:{code}:{bkey}",
                            label=f"{code} · {blabel}" + (f" · {offer}" if offer else ""), type="coupon", why=why, line=ctx, heading=heading,
                            extra={"offer": offer, "link_type": link.type if link is not None else "",
                                   "brand": blabel}))
    return out


# ---------------------------------------------------------------- aggregation for the site

STANDING_SHARE = 0.25     # in at least this share of a channel's descriptions ...
STANDING_MIN = 3          # ... and at least this many videos: part of the channel's footer
HERO_MIN = 3              # a YouTube video linked from this many of a channel's videos is a hero video
BEST_ORDER = ["sponsor", "affiliate", "short", "booking", "own", "other"]
BUCKET_BYTES = 250_000
VL_TYPES = {"sponsor", "affiliate", "own", "booking", "coupon"}


def promo_only(l: Link, paid) -> None:
    """Promo words alone ("free trial", "% off", "use code") are not proof of a sponsor:
    referral and affiliate links use them too. Such a link stays a sponsor only
    when the video declares paid promotion; otherwise it is an affiliate link
    marked as a promo offer. A sponsor named in the description is decided
    earlier, in extract(), and is not touched here.
    """
    if l.type != "sponsor" or not l.why.startswith("promo-code words"):
        return
    if paid:
        l.why += " + declared paid promotion"
    else:
        l.type = "affiliate"
        l.why += ", no paid-promotion flag: promo offer"
        l.extra["promo"] = True


def analyse(videos, detail_ids: set[str] | None = None) -> dict:
    """Group the links of many descriptions.

    `videos` yields (video_id, channel_id, channel_name, channel_handle, description,
    views, published_epoch, paid, title). Returns occurrences grouped by
    (type, key, channel, url), the final type per group, and per-video link lists
    for `detail_ids`.
    """
    detail_ids = detail_ids or set()
    occ: dict[tuple, dict] = {}          # (type, key, cid, url) -> group
    chan_desc: dict[str, int] = {}       # channel -> descriptions with text
    chan_key: dict[tuple, int] = {}      # (cid, key) -> videos containing key
    key_chans: dict[str, set] = {}       # key -> channels using it
    tokens: dict[str, set] = {}
    handles: dict[str, str] = {}
    per_video: dict[str, list] = {}
    for vid, cid, name, handle, text, views, pub, paid, title in videos:
        if cid not in tokens:
            tokens[cid] = own_tokens(name, handle)
            handles[cid] = (handle or "").lstrip("@").lower()
        if not text:
            continue
        chan_desc[cid] = chan_desc.get(cid, 0) + 1
        seen_keys = set()
        for l in extract(text, name, handle):
            promo_only(l, paid)
            gk = (l.type, l.key, cid, l.url)
            g = occ.get(gk)
            if g is None:
                g = occ[gk] = {"label": l.label, "line": l.line, "heading": l.heading, "why": l.why,
                               "short": l.short, "host": l.host, "vids": set(), "views": 0,
                               "paid": 0, "last": (-1, "", ""), "pos": l.pos,
                               "aff": bool(l.extra.get("affiliate")), "group": l.extra.get("group", ""),
                               "promo": bool(l.extra.get("promo")),
                               "vp": {}, "vl": {}, "biz": False}
            g["biz"] = g["biz"] or bool(l.extra.get("biz"))
            if vid not in g["vids"]:
                g["vids"].add(vid)
                g["views"] += views or 0
                g["paid"] += 1 if paid else 0
                g["vp"][vid] = (pub or 0, views or 0, 1 if paid else 0)
                if l.type in VL_TYPES or l.short:     # each video's line, for Channelytics
                    g["vl"][vid] = l.line
                if (pub or 0) > g["last"][0]:
                    g["last"] = (pub or 0, vid, title or "")
                    g["line"], g["heading"] = l.line, l.heading
            if l.key not in seen_keys:
                seen_keys.add(l.key)
                chan_key[(cid, l.key)] = chan_key.get((cid, l.key), 0) + 1
                key_chans.setdefault(l.key, set()).add(cid)
            if vid in detail_ids:
                per_video.setdefault(vid, []).append((l.pos, gk))

    # Final types and markers, now that repeat rates are known.
    for (typ, key, cid, url), g in occ.items():
        n = chan_key.get((cid, key), 0)
        share = n / max(1, chan_desc.get(cid, 1))
        standing = n >= STANDING_MIN and share >= STANDING_SHARE
        g["type"], g["sub"] = typ, ""
        if typ == "sponsor" and standing and g["why"].startswith("promo-code words"):
            # A footer link with a code is there in every video, so the video's paid-promotion
            # flag is about something else: an ongoing deal or the creator's own offer.
            typ = g["type"] = "affiliate"
            g["promo"] = True
            g["why"] = g["why"].replace(" + declared paid promotion", "") + \
                ", in most of this channel's videos: promo offer"
        if typ == "other" and standing and len(key_chans.get(key, ())) <= 2:
            g["type"], g["why"] = "own", "in most of this channel's videos; no other channel uses it"
        elif typ == "people":
            handle = key.split(":")[-1]
            flat = re.sub(r"[^a-z0-9]", "", handle)
            mine = standing or handle == handles.get(cid) or \
                any(len(t) >= 4 and (t in flat or (len(flat) >= 5 and flat in t)) for t in tokens.get(cid, ()))
            g["sub"] = "self" if mine else "other"
        elif typ == "email":
            local, _, domain = key[6:].partition("@")
            flats = [re.sub(r"[^a-z0-9]", "", x) for x in (local, domain.rsplit(".", 1)[0])]
            mine = standing or any(len(t) >= 4 and any(t in f or (len(f) >= 5 and f in t) for f in flats)
                                   for t in tokens.get(cid, ()))
            g["sub"] = ",".join(["self" if mine else "other"] + (["biz"] if g["biz"] else []))
        elif typ == "youtube":
            if key.startswith("yt:c:"):
                g["sub"] = "self" if key[5:].lstrip("@") in (handles.get(cid), cid.lower()) else "channel"
            elif key.startswith("yt:v:") and n >= HERO_MIN:
                g["sub"] = "hero"
        elif standing and typ in ("own", "affiliate", "booking", "short", "coupon"):
            g["sub"] = "standing"
        if typ == "sponsor" and g.get("aff"):
            g["sub"] = "afftrack"      # a sponsor's link that also carries affiliate tracking
        if typ == "affiliate" and g.get("promo"):
            g["sub"] = ",".join(x for x in (g["sub"], "promo") if x)
    return {"occ": occ, "per_video": per_video, "chan_desc": chan_desc}


def best_link(groups: list[tuple]) -> tuple | None:
    """The link most likely to be the promotion: (type, url, host) or None."""
    best = None
    for pos, g in groups:
        t = g["type"]
        if t not in BEST_ORDER:
            continue
        rank = (BEST_ORDER.index(t), pos)
        if best is None or rank < best[0]:
            best = (rank, g)
    return None if best is None else best[1]


WINDOWS = (30, 90, 365)    # days: the Links page's period filter


def write_site(result: dict, out: Path, ch_index: dict, video_owner: dict, titles: dict,
               write, now: float | None = None, channels: dict | None = None) -> dict:
    """links/<type>.json (items) and links/<type>-<n>.json (rows, loaded on click).

    Rows and items carry `w`: their counts for videos published in the last
    30, 90 and 365 days before `now`, for the page's period filter.
    """
    import shutil
    import time
    now = now or time.time()
    # Tracked channels by lower-case id and handle: a channel link shows the
    # channel's name, and a link to another tracked channel is marked.
    tracked: dict[str, tuple[str, str]] = {}
    for c_id, (c_name, c_handle) in (channels or {}).items():
        tracked[c_id.lower()] = (c_id, c_name)
        if c_handle:
            tracked["@" + c_handle.lstrip("@").lower()] = (c_id, c_name)
    cut = [now - d * 86400 for d in WINDOWS]
    ldir = out / "links"
    if ldir.exists():
        shutil.rmtree(ldir)
    ldir.mkdir(parents=True)
    by_type: dict[str, dict[str, list]] = {t: {} for t in TYPES}
    for (typ, key, cid, url), g in result["occ"].items():
        if cid not in ch_index:
            continue
        t = g["type"]
        sub = g["sub"]
        if t == "youtube" and key.startswith("yt:v:"):
            owner = video_owner.get(key[5:])
            if owner and owner != cid and sub != "hero":
                sub = "cross"
        if t == "youtube" and key.startswith("yt:c:") and key[5:] in tracked:
            sub = "self" if tracked[key[5:]][0] == cid else "cross"
        row = [key, ch_index[cid], url, g["line"], g["heading"], len(g["vids"]), g["views"],
               g["paid"], g["last"][0], g["last"][1], g["last"][2], g["why"], int(g["short"]), sub, t,
               [[sum(1 for p, _, _ in g["vp"].values() if p >= c),
                 sum(pd for p, _, pd in g["vp"].values() if p >= c)] for c in cut]]
        if t != "short":
            by_type[t].setdefault(key, []).append((row, g))
        if g["short"]:
            by_type["short"].setdefault(g["host"], []).append(([g["host"]] + row[1:], g))

    sizes: dict[str, int] = {}
    counts: dict[str, int] = {}
    channels_of: dict[str, list] = {}       # type -> the channel rows using each item
    row_cols = ["key", "c", "url", "line", "head", "n", "views", "paid", "p", "vid", "vt", "why",
                "short", "sub", "type", "w"]
    for t, items in by_type.items():
        # Item list: one row per key.
        # Pack items into files of about BUCKET_BYTES, biggest first; an item
        # bigger than that (bit.ly) gets a file of its own.
        enc = {k: len(json.dumps([r for r, _ in rows], ensure_ascii=False)) for k, rows in items.items()}
        bucket_of: dict[str, int] = {}
        buckets: list[list] = []
        fill: list[int] = []
        for key in sorted(items, key=lambda k: -enc[k]):
            b = next((i for i, f in enumerate(fill) if f + enc[key] <= BUCKET_BYTES), None)
            if b is None:
                buckets.append([])
                fill.append(0)
                b = len(buckets) - 1
            fill[b] += enc[key]
            bucket_of[key] = b
            buckets[b].extend(r for r, _ in items[key])
        nb = len(buckets)
        item_rows = []
        for key, rows in items.items():
            b = bucket_of[key]
            # Per channel: its videos with this key, merged over the key's URLs,
            # so the page can add up exact counts for any channel filter and period.
            per_ch: dict[int, dict] = {}
            for r, g in rows:
                per_ch.setdefault(r[1], {}).update(g["vp"])
            cs = []
            for c, vp in sorted(per_ch.items()):
                e = [c, max(p for p, _, _ in vp.values())]
                for lo in [None] + cut:
                    sel = [x for x in vp.values() if lo is None or x[0] >= lo]
                    e += [len(sel), sum(x[1] for x in sel), sum(x[2] for x in sel)]
                cs.append(e)
            subs = sorted({x for r, _ in rows for x in r[13].split(",") if x})
            label = rows[0][1]["label"] if t != "short" else key
            if key.startswith("yt:v:") and titles.get(key[5:]):
                label = titles[key[5:]]
            if key.startswith("yt:c:") and key[5:] in tracked:
                label = f"{tracked[key[5:]][1]} ({rows[0][1]['label']})"
            group = rows[0][1]["group"] if t in ("people", "youtube") else ""
            item_rows.append([key, label, sum(e[2] for e in cs), len(cs), sum(e[3] for e in cs),
                              max(e[1] for e in cs), sum(e[4] for e in cs), sum(r[12] for r, _ in rows),
                              ",".join(subs), b, len(rows), group, cs])
        item_rows.sort(key=lambda r: (-r[3], -r[2]))
        counts[t] = len(item_rows)
        channels_of[t] = [[e[0] for e in r[12]] for r in item_rows]
        sizes[f"links/{t}.json"] = write(ldir, f"{t}.json", {
            "cols": ["key", "label", "videos", "channels", "views", "last", "paid", "short", "subs",
                     "bucket", "urls", "group", "cs"],
            "cs": "per channel: [channel, latest use, then videos, views, paid for all time, 30, 90 and 365 days]",
            "rows": item_rows, "buckets": nb})
        tb = 0
        for i, rows in enumerate(buckets):
            tb += write(ldir, f"{t}-{i}.json", {"cols": row_cols, "rows": rows})
        sizes[f"links/{t}-*.json ({nb} files)"] = tb
    return {"sizes": sizes, "counts": counts, "channels": channels_of}
