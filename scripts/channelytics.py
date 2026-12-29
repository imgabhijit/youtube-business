"""Channelytics: one data file per channel (site/data/channels/<id>.json).

What a channel page shows at a glance:
    about      the channel's About text and join date (fetched with the channel stats)
    views      views gained in the last 24 h, 7 d and 28 d, an estimate: the sum of every
               tracked video's daily view change (videos published inside the window count
               all their views). A window needs a snapshot from its first day; until then
               it says how many more days it needs.
    content    uploads per week now and usually, the usual gap and posting days, the
               long/Shorts split, median views, and uploads per month for 24 months
    promos     every brand or link the channel promotes in its descriptions (sponsors,
               affiliates, own products, booking, short links), with coupon codes
               merged into the brand they belong to, first and last use, and the videos
    links      the channel's standing links: the footer it puts on most videos
    videos     every tracked video with views gained in 24 h and 7 d, tag and promotion types

The description itself is never published: only links and the line each one sits on.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

import links as links_mod

WINDOWS = (1, 7, 28)
PROMO_TYPES = ("sponsor", "affiliate", "own", "booking", "short", "coupon")
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
LINK_GROUPS = {"people": "Socials and profiles", "youtube": "YouTube", "own": "Website and own products",
               "other": "Website and own products", "booking": "Booking and contact",
               "sponsor": "Standing deals and affiliate links", "affiliate": "Standing deals and affiliate links",
               "short": "Standing deals and affiliate links", "coupon": "Standing deals and affiliate links",
               "email": "Email"}
TYPE_RANK = {"sponsor": 0, "affiliate": 1, "own": 2, "booking": 3, "short": 4, "coupon": 5}


def _epoch(ts: str | None) -> int | None:
    if not ts:
        return None
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())


# ---------------------------------------------------------------- views gained

def snapshot_views(conn: sqlite3.Connection, tz: ZoneInfo) -> tuple[list[str], dict]:
    """(sorted local snapshot dates, {date: {video: views}}) for the dates the windows need.

    A video is snapshotted once a day (the 20-hour rule), so its local date names the day.
    """
    offset = datetime.now(tz).utcoffset() or timedelta(0)
    mod = f"{int(offset.total_seconds() // 60):+d} minutes"
    dates = [r[0] for r in conn.execute(
        "SELECT DISTINCT date(snap_time, ?) FROM video_snapshots ORDER BY 1", (mod,))]
    if not dates:
        return [], {}
    last = date.fromisoformat(dates[-1])
    need = {(last - timedelta(days=d)).isoformat() for d in (0, 1, 2, 7, 14, 28)} & set(dates)
    by_date: dict[str, dict[str, int]] = {d: {} for d in need}
    lo = min(need)
    for vid, d, views in conn.execute(
            "SELECT video_id, date(snap_time, ?), views FROM video_snapshots "
            "WHERE snap_time >= ? AND views IS NOT NULL",
            (mod, (datetime.fromisoformat(lo) - timedelta(days=1)).isoformat())):
        if d in by_date:
            by_date[d][vid] = views
    return dates, by_date


def video_gains(by_date: dict, end: str, start: str, published: dict, tz: ZoneInfo) -> dict[str, int]:
    """Views each video gained between the snapshots of two local dates.

    A video with no snapshot on `start` counts all its views if it was published on
    or after that day (it is new); otherwise it is left out.
    """
    if end not in by_date or start not in by_date:
        return {}
    first = datetime.fromisoformat(start).replace(tzinfo=tz).timestamp()
    base = by_date[start]
    out = {}
    for vid, now_views in by_date[end].items():
        b = base.get(vid)
        if b is None:
            p = published.get(vid)
            if p is None or p < first:
                continue
            b = 0
        out[vid] = max(0, now_views - b)
    return out


def windows(dates: list[str], by_date: dict, published: dict, tz: ZoneInfo) -> dict:
    """Per window: per-video gains now and in the window before, or how long until it exists."""
    res = {}
    if not dates:
        return {n: {"wait": n, "now": None, "prev": None} for n in WINDOWS}
    last, first = date.fromisoformat(dates[-1]), date.fromisoformat(dates[0])
    have = set(dates)
    day = lambda k: (last - timedelta(days=k)).isoformat()
    for n in WINDOWS:
        if day(n) in have:
            prev = video_gains(by_date, day(n), day(2 * n), published, tz) if day(2 * n) in have else None
            res[n] = {"wait": None, "now": video_gains(by_date, day(0), day(n), published, tz), "prev": prev}
        else:
            span = (last - first).days
            res[n] = {"wait": max(1, n - span) if span < n else None, "now": None, "prev": None}
    return res


# ---------------------------------------------------------------- content

def content_stats(rows: list[tuple], ref: float, tz: ZoneInfo, latest_views: dict) -> tuple[dict, list]:
    """rows: (video_id, published_epoch, format) for one channel's videos."""
    rows = [r for r in rows if r[1]]
    rows.sort(key=lambda r: r[1])
    pubs = [p for _, p, _ in rows]
    year = [p for p in pubs if p >= ref - 365 * 86400]
    first = pubs[0] if pubs else None
    weeks_year = min(52.14, max(1.0, (ref - first) / 604800)) if first else 1.0
    recent = pubs[-51:]
    gaps = [(b - a) / 86400 for a, b in zip(recent, recent[1:])]
    days: dict[int, int] = {}
    for p in year or pubs[-100:]:
        wd = datetime.fromtimestamp(p, tz).weekday()
        days[wd] = days.get(wd, 0) + 1
    total = sum(days.values())
    top = sorted(days.items(), key=lambda kv: -kv[1])
    usual = [WEEKDAYS[d] for d, n in top[:2] if total >= 8 and n / total >= 0.2]

    def med(fmt):
        vs = [latest_views.get(v) for v, p, f in rows if f == fmt and p <= ref - 7 * 86400]
        vs = [x for x in vs if x is not None][-30:]
        return int(median(vs)) if vs else None

    stats = {
        "long": sum(1 for r in rows if r[2] == "long"),
        "short": sum(1 for r in rows if r[2] == "short"),
        "wk_now": round(sum(1 for p in pubs if p >= ref - 28 * 86400) / 4, 1),
        "wk_usual": round(len(year) / weeks_year, 1) if year else 0,
        "gap": round(median(gaps), 1) if gaps else None,
        "days": usual,
        "med_long": med("long"),
        "med_short": med("short"),
        "last": pubs[-1] if pubs else None,
    }
    # Uploads per month, the last 24 months: [YYYY-MM, long, short].
    end = datetime.fromtimestamp(ref, tz)
    months = []
    y, m = end.year, end.month
    for _ in range(24):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    count = {k: [0, 0] for k in months}
    for _, p, f in rows:
        k = datetime.fromtimestamp(p, tz).strftime("%Y-%m")
        if k in count:
            count[k][0 if f == "long" else 1] += 1
    return stats, [[k, *count[k]] for k in months]


# ---------------------------------------------------------------- promotions and links

def brand_flat(host: str) -> str:
    """The brand part of a host, as links._brand_key reads it ("kittl" for kittl.pxf.io)."""
    parts = host.split(".")
    base = ".".join(parts[-2:]) if len(parts) >= 2 else host
    if base in links_mod.AFFILIATE_HOSTS and len(parts) >= 3:
        return links_mod._flat(parts[-3])
    return links_mod._flat(parts[-2] if len(parts) >= 2 else host)


def channel_links(analysis: dict) -> dict[str, dict]:
    """Group the link analysis by channel: {cid: {(type, key): merged group}}."""
    out: dict[str, dict] = {}
    for (typ, key, cid, url), g in analysis["occ"].items():
        t = g["type"]
        label = g["label"]
        if g["short"] and t == "sponsor":
            # Short links share their host as key (bit.ly). A sponsor's gets a row of its
            # own, since each one is a different deal; affiliate gear links (geni.us,
            # thousands on some channels) stay grouped by host.
            key = f"s:{url}"
            label = re.sub(r"^https?://(www\.)?", "", url).rstrip("/")
        m = out.setdefault(cid, {}).get((t, key))
        if m is None:
            m = out[cid][(t, key)] = {"type": t, "key": key, "label": label, "host": g["host"],
                                      "urls": {}, "vp": {}, "vl": {}, "subs": set(), "last": (-1, ""),
                                      "line": g["line"], "group": g.get("group", ""), "short": False}
        m["urls"][url] = m["urls"].get(url, 0) + len(g["vids"])
        m["short"] = m["short"] or bool(g["short"])
        m["vp"].update(g["vp"])
        m["vl"].update(g.get("vl", {}))
        m["subs"].update(x for x in g["sub"].split(",") if x)
        if g["last"][0] > m["last"][0]:
            m["last"] = (g["last"][0], g["line"])
            m["line"] = g["line"]
    return out


def promotions(groups: dict) -> list[dict]:
    """The channel's promotions: one per brand or link, coupon codes merged into their brand."""
    rows = [dict(g) for (t, _), g in groups.items() if t in PROMO_TYPES and t != "coupon"]
    for r in rows:
        r["codes"] = []
        r["vp"], r["vl"] = dict(r["vp"]), dict(r["vl"])
        r["bf"] = brand_flat(r["host"]) if r["host"] not in ("", "@", "?") else ""
    by_brand: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: (TYPE_RANK[r["type"]], -len(r["vp"]))):
        if r["bf"]:
            by_brand.setdefault(r["bf"], r)
    loose: dict[str, dict] = {}
    for (t, key), g in groups.items():
        if t != "coupon":
            continue
        _, code, bkey = (key.split(":", 2) + ["", ""])[:3]
        target = by_brand.get(bkey) if bkey else None
        if target is None:
            parts = g["label"].split(" · ")
            target = loose.get(bkey or code)
            if target is None:
                target = loose[bkey or code] = {
                    "type": "coupon", "key": f"coupon:{bkey or code}", "label": parts[1] if len(parts) > 1 else code,
                    "host": bkey, "urls": {}, "vp": {}, "vl": {}, "subs": set(g["subs"]), "last": (-1, ""),
                    "line": g["line"], "codes": [], "bf": bkey, "short": False}
        if code not in target["codes"]:
            target["codes"].append(code)
        for vid, x in g["vp"].items():
            if vid not in target["vp"]:
                target["vp"][vid] = x
                target["vl"][vid] = g["vl"].get(vid, g["line"])
        if g["last"][0] > target["last"][0]:
            target["last"] = g["last"]
            target["line"] = g["line"]
    return rows + list(loose.values())


def promo_rows(promos: list[dict], row_of: dict[str, int], texts: list[str]) -> list[list]:
    """One row per promotion. Its videos are row numbers in the file's video list
    (which holds their title, date, views and paid flag). Lines are numbers in the
    file's `texts`, where each distinct line is stored once (footers repeat a lot):
    `line` for the latest line, `li` for each video's."""
    pool: dict[str, int] = {t: i for i, t in enumerate(texts)}

    def tid(t: str) -> int:
        if t not in pool:
            pool[t] = len(texts)
            texts.append(t)
        return pool[t]

    out = []
    for r in promos:
        vids = sorted((row_of[v], v, x) for v, x in r["vp"].items() if v in row_of)
        if not vids:
            continue
        line = r["line"]
        url = max(r["urls"], key=r["urls"].get) if r["urls"] else ""
        out.append([
            r["key"], r["label"], r["type"], ",".join(sorted(r["subs"])), r["codes"],
            min(x[0] for _, _, x in vids), max(x[0] for _, _, x in vids), len(vids),
            sum(x[1] for _, _, x in vids), sum(x[2] for _, _, x in vids), url, tid(line),
            [i for i, _, _ in vids], [tid(r["vl"].get(v, line)) for _, v, _ in vids], int(r["short"])])
    out.sort(key=lambda r: -r[6])
    return out


PROMO_COLS = ["key", "label", "type", "subs", "codes", "first", "last", "n", "views", "paid", "url",
              "line", "vids", "li", "short"]


def standing_links(groups: dict, n_desc: int) -> list[list]:
    """The links on most of the channel's videos: [group, label, url, videos, share, type]."""
    out = []
    for (t, key), g in groups.items():
        n = len(g["vp"])
        share = n / max(1, n_desc)
        if n < links_mod.STANDING_MIN or share < links_mod.STANDING_SHARE:
            continue
        url = max(g["urls"], key=g["urls"].get)
        out.append([LINK_GROUPS.get(t, "Other"), g["label"], url, n, round(share, 3), t])
    order = list(dict.fromkeys(LINK_GROUPS.values()))
    out.sort(key=lambda r: (order.index(r[0]) if r[0] in order else 99, -r[3]))
    return out


def contacts(groups: dict, n_desc: int) -> list[list]:
    """The channel's own emails and WhatsApp numbers (Own marker), most used first:
    [kind, label, url, videos, share, markers, last used]. Other people's contacts
    found in its descriptions stay on the Links page, not here."""
    out = []
    for (t, key), g in groups.items():
        if t == "email":
            kind = "email"
        elif t == "people" and key.startswith("s:whatsapp:") and key != "s:whatsapp:contacts":
            # (s:whatsapp:contacts alone is a WhatsApp link with no number in it)
            kind = "whatsapp"
        else:
            continue
        subs = set(g["subs"])
        standing = (len(g["vp"]) >= links_mod.STANDING_MIN
                    and len(g["vp"]) / max(1, n_desc) >= links_mod.STANDING_SHARE)
        if kind == "whatsapp" and standing:
            subs.add("self")         # a number in most of the channel's videos is its own
        if "self" not in subs:
            continue
        url = max(g["urls"], key=g["urls"].get)
        out.append([kind, g["label"], url, len(g["vp"]), round(len(g["vp"]) / max(1, n_desc), 3),
                    ",".join(sorted(subs)), max(x[0] for x in g["vp"].values())])
    out.sort(key=lambda r: ("self" not in r[5].split(","), r[0] != "email", -r[3]))
    return out


# ---------------------------------------------------------------- build

def build(conn: sqlite3.Connection, out: Path, write, *, tz: ZoneInfo, channel_rows: list,
          videos: list, latest_views: dict, analysis: dict, top_tag, ref: float | None = None,
          outlier=lambda vid: None) -> dict:
    """Write channels/<id>.json for every channel. Returns per-channel summary columns
    for channels.json: {cid: {joined, v1, v7, v28, sp90, sp_last}} and the byte size.

    `videos` rows: (video_id, channel_id, title, published_at, format, live_state, paid).
    """
    cdir = out / "channels"
    if cdir.exists():
        shutil.rmtree(cdir)
    cdir.mkdir(parents=True)

    about = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
        """SELECT channel_id, description, published_at,
                  (SELECT view_count FROM channel_snapshots s WHERE s.channel_id = c.channel_id
                   ORDER BY snap_date DESC LIMIT 1)
           FROM channels c""")}
    published = {v[0]: _epoch(v[3]) for v in videos}
    dates, by_date = snapshot_views(conn, tz)
    win = windows(dates, by_date, published, tz)
    if ref is None:     # the end of the latest snapshot day, so a rebuild gives the same file
        ref = (datetime.fromisoformat(dates[-1]).replace(tzinfo=tz) + timedelta(days=1)).timestamp()             if dates else datetime.now(timezone.utc).timestamp()
    by_channel: dict[str, list] = {}
    for v in videos:
        by_channel.setdefault(v[1], []).append(v)
    grouped = channel_links(analysis)
    summary: dict[str, dict] = {}
    size = 0
    for r in channel_rows:
        cid = r[0]
        vids = by_channel.get(cid, [])
        ids = [v[0] for v in vids]
        views = {}
        for n in WINDOWS:
            w = win[n]
            if w["now"] is None:
                views[str(n)] = {"g": None, "prev": None, "wait": w["wait"]}
                continue
            g = sum(w["now"].get(v, 0) for v in ids)
            prev = sum(w["prev"].get(v, 0) for v in ids) if w["prev"] is not None else None
            views[str(n)] = {"g": g, "prev": prev, "wait": None}
        stats, months = content_stats([(v[0], published.get(v[0]), v[4]) for v in vids], ref, tz, latest_views)
        groups = grouped.get(cid, {})
        promos = promotions(groups)
        types_of: dict[str, set] = {}
        for p in promos:
            for v in p["vp"]:
                types_of.setdefault(v, set()).add(p["type"])
                if p["codes"]:
                    types_of[v].add("coupon")
        g1 = win[1]["now"] or {}
        g7 = win[7]["now"] or {}
        vrows = sorted(([v[0], v[2], published.get(v[0]), "S" if v[4] == "short" else "L", latest_views.get(v[0]),
                         g1.get(v[0]) if win[1]["now"] is not None else None,
                         g7.get(v[0]) if win[7]["now"] is not None else None,
                         top_tag(v[0]), int(bool(v[6])),
                         ",".join(sorted(types_of.get(v[0], ()), key=TYPE_RANK.get)), outlier(v[0])] for v in vids),
                       key=lambda x: -(x[2] or 0))
        texts: list[str] = []
        prow = promo_rows(promos, {row[0]: i for i, row in enumerate(vrows)}, texts)
        desc, joined, total = about.get(cid, (None, None, None))
        payload = {
            "id": cid, "about": desc, "joined": _epoch(joined), "total_views": total,
            "as_of": dates[-1] if dates else None, "days": len(dates),
            "views": views, "content": stats, "months": months,
            "promos": {"cols": PROMO_COLS, "rows": prow}, "texts": texts,
            "links": standing_links(groups, analysis["chan_desc"].get(cid, 0)),
            "contacts": (cts := contacts(groups, analysis["chan_desc"].get(cid, 0))),
            "videos": {"cols": ["id", "t", "p", "f", "v", "d1", "d7", "tag", "paid", "pt", "o"], "rows": vrows},
        }
        size += write(cdir, f"{cid}.json", payload)
        cut90 = ref - 90 * 86400
        sp = [p for p in promos if p["type"] == "sponsor"]
        summary[cid] = {
            "joined": _epoch(joined),
            "v1": views["1"]["g"], "v7": views["7"]["g"], "v28": views["28"]["g"],
            "sp90": sum(1 for p in sp if max(x[0] for x in p["vp"].values()) >= cut90),
            "sp_last": max((max(x[0] for x in p["vp"].values()) for p in sp), default=None),
            # The channel's own email used on most videos, for the Channels list.
            "email": next((c[1] for c in cts if c[0] == "email" and "self" in c[5].split(",")), None),
        }
    return {"summary": summary, "size": size, "dates": dates}
