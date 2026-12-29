"""Step K: write the site's JSON (roadmap sections 9 and 7.5) into site/data/.

Files (each list is {"cols": [...], "rows": [[...], ...]} to keep them small):
    meta.json              run time, quota, counts, thresholds for near-misses
    channels.json          all channels with stats, tag counts and Channelytics summary
    channels/<id>.json     Channelytics: one file per channel (scripts/channelytics.py)
    trending.json          videos tagged trending today (0-7 days, outlier 2x+)
    rising.json            videos tagged rising today (8-90 days, outlier 2x+, still gaining)
    evergreen.json         videos tagged evergreen today (+ days beating recent uploads)
    strong_evergreen.json  videos tagged strong evergreen (+ days, and the 4 weekly scores)
    movers.json            movers: videos of any age gaining 100+ views a day over any window
                           (24 h ... 28 days), each window's gain and x the channel's recent
                           uploads' gain over the same window
    all_videos.json        every tracked video, compact
    promoted.json          paid-promotion videos with their most likely promotion link
    videos/<id>.json       detail for tagged and promoted videos: 28-day snapshot series
                           and every link in the description, typed
    links/<type>.json      Phase 4c: one row per site, profile or linked video, per type
    links/<type>-<n>.json  the links behind those rows (one per channel and URL), loaded on click

Videos refer to their channel by its row number in channels.json ("c").
Codes used in the JSON: format L/S (long/short); tag T/R/E/S (trending, rising, evergreen,
strong evergreen); "o" outlier = views / expected, "n" normal = median views of the 10
uploads before it, "sh" age shape; "mb" yardstick of the x columns r/w/o (recent uploads,
8-180 days, old catalogue). Thumbnails are not stored: the API's URL is
https://i.ytimg.com/vi/<id>/mqdefault.jpg and the site builds it from the ID.

Usage:
    python scripts/build_site_data.py [--out site/data]
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import channelytics
import db
import links as links_mod
from fetch import ROOT, load_settings, log

FORMAT = {"long": "L", "short": "S"}
MBASIS = {"recent": "r", "wide": "w", "old_catalogue": "o"}
WINDOWS = (1, 2, 3, 7, 14, 28)
TAG = {"trending": "T", "rising": "R", "evergreen": "E", "strong_evergreen": "S"}
TAG_RANK = {"S": 4, "E": 3, "R": 2, "T": 1}


def epoch(ts: str | None) -> int | None:
    if not ts:
        return None
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())


def r2(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


def rnd(x: float | None) -> int | None:
    return None if x is None else int(round(x))


def load_niches() -> list[dict]:
    """config/niches.csv: the niches and their names, in the order the site shows them."""
    path = ROOT / "config" / "niches.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def link_masks(items: dict, ch_rows: list[dict], niches: list[dict]) -> dict:
    """Links page tab counts for any choice of niches, without loading the lists.

    `items`: type -> one set of channel rows per site. Each site becomes a bit mask of the
    niches (bit i) of its active channels and (bit i + number of niches) of its inactive
    ones; {mask: number of sites}. A site counts for a choice when its mask shares a bit
    with it. `main` uses each channel's main niche, `any` its second one too.
    """
    pos = {n["key"]: i for i, n in enumerate(niches)}

    def mask(cs, also: bool) -> int:
        m = 0
        for c in cs:
            r = ch_rows[c]
            for key in [r["niche"]] + (r["also"] if also else []):
                if key in pos:
                    m |= 1 << (pos[key] + (len(niches) if r["status"] == "inactive" else 0))
        return m

    out = {}
    for t, sites in items.items():
        out[t] = {"main": {}, "any": {}}
        for cs in sites:
            for name, also in (("main", False), ("any", True)):
                m = mask(cs, also)
                out[t][name][m] = out[t][name].get(m, 0) + 1
    return out


def write(out: Path, name: str, payload) -> int:
    path = out / name
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    path.write_text(text, encoding="utf-8")
    return len(text.encode("utf-8"))


def build(conn: sqlite3.Connection, settings: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    tz = ZoneInfo(settings["timezone"])

    score_date = conn.execute("SELECT MAX(score_date) FROM video_scores").fetchone()[0]
    sizes: dict[str, int] = {}
    # Videos refer to channels by their position in channels.json (saves ~2 MB).
    channel_rows = conn.execute(
        """SELECT channel_id, name, handle, niche, language, country, thumbnail_url
           FROM channels WHERE active=1 ORDER BY name COLLATE NOCASE""").fetchall()
    ch_index = {r[0]: i for i, r in enumerate(channel_rows)}
    # Niches (section 20): one main and sometimes a second per channel. The site gets its
    # niche selector only when the channels use the keys of config/niches.csv.
    statuses = dict(conn.execute("SELECT channel_id, status FROM channels"))
    also: dict[str, list[str]] = {}
    for cid, niche in conn.execute("SELECT channel_id, niche FROM channel_niches WHERE is_main=0"):
        also.setdefault(cid, []).append(niche)
    niches = load_niches()
    if not {r[3] for r in channel_rows} & {n["key"] for n in niches}:
        niches = []

    # -- latest views per video ---------------------------------------------
    latest_views: dict[str, int] = {}
    for vid, views in conn.execute("""
            SELECT s.video_id, s.views FROM video_snapshots s
            JOIN (SELECT video_id, MAX(snap_time) t FROM video_snapshots GROUP BY video_id) m
              ON m.video_id = s.video_id AND m.t = s.snap_time"""):
        latest_views[vid] = views

    # -- today's scores and tags ----------------------------------------------
    scores: dict[str, tuple] = {}
    daily: dict[str, tuple] = {}     # m1, share, xr, d7, k7, d28, k28 (section 7.6)
    sx: dict[str, dict] = {}      # normal, shape, expected, gains and x per window
    if score_date:
        for row in conn.execute(
                """SELECT video_id, outlier, basis, g1, g7, vph, m1, share, xr, d7, k7, d28, k28,
                          normal, n_prev, shape, expected, g2, g3, g14, g28, x7, x14, x2, x3, x28, mbasis
                   FROM video_scores WHERE score_date=?""", (score_date,)):
            vid, o, basis, g1, g7, vph = row[:6]
            scores[vid] = (o, row[13], g1, g7, vph)          # normal in place of the old basis
            daily[vid] = tuple(row[6:13])
            (normal, n_prev, shape, expected, g2, g3, g14, g28, x7, x14, x2, x3, x28, mbasis) = row[13:]
            sx[vid] = {"normal": normal, "n_prev": n_prev, "shape": shape, "expected": expected,
                          "g": {1: g1, 2: g2, 3: g3, 7: g7, 14: g14, 28: g28},
                          "x": {1: row[8], 2: x2, 3: x3, 7: x7, 14: x14, 28: x28}, "mbasis": mbasis}
    tags: dict[str, dict[str, tuple]] = {}
    if score_date:
        for vid, tag, ratio, gain, basis in conn.execute(
                "SELECT video_id, tag, ratio, gain, basis FROM video_tags WHERE tag_date=?",
                (score_date,)):
            tags.setdefault(vid, {})[tag] = (ratio, gain, basis)

    # -- videos -----------------------------------------------------------------
    videos = conn.execute("""
        SELECT v.video_id, v.channel_id, v.title, v.published_at, v.format, v.live_state,
               v.has_paid_promotion
        FROM videos v JOIN channels c USING (channel_id)
        WHERE c.active=1 AND v.status='active' AND v.last_seen IS NOT NULL""").fetchall()

    def top_tag(vid: str) -> str | None:
        codes = [TAG[t] for t in tags.get(vid, {})]
        return max(codes, key=TAG_RANK.get) if codes else None

    # -- all videos (compact) -------------------------------------------------
    cols_all = ["id", "c", "t", "p", "f", "v", "g1", "g7", "o", "n", "tag"]
    rows_all = []
    for vid, cid, title, pub, fmt, live, _ in videos:
        o, normal, g1, g7, _vph = scores.get(vid, (None, None, None, None, None))
        rows_all.append([vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"),
                         latest_views.get(vid), g1, g7, r2(o), rnd(normal), top_tag(vid)])
    sizes["all_videos.json"] = write(out, "all_videos.json", {"cols": cols_all, "rows": rows_all})

    # -- tag lists ----------------------------------------------------------------
    by_id = {r[0]: r for r in videos}
    list_cols = ["id", "c", "t", "p", "f", "v", "g1", "g7", "vph", "o", "n", "sh", "x7", "tag"]

    def list_row(vid: str, tag: str | None = None) -> list:
        _, cid, title, pub, fmt, _, _ = by_id[vid]
        o, normal, g1, g7, vph = scores.get(vid, (None, None, None, None, None))
        e = sx.get(vid, {})
        return [vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"), latest_views.get(vid),
                g1, g7, r2(vph), r2(o), rnd(normal), r2(e.get("shape")), r2(e.get("x", {}).get(7)),
                top_tag(vid)]

    def tagged(tag: str) -> list[str]:
        return [vid for vid, t in tags.items() if tag in t and vid in by_id]

    for tag, name in (("trending", "trending.json"), ("rising", "rising.json")):
        rows = [list_row(vid, tag) for vid in tagged(tag)]
        sizes[name] = write(out, name, {"cols": list_cols, "rows": rows})

    # Weekly checkpoints for evergreen pages: today, -7, -14, -21 days (+/- 1 day).
    window = settings["evergreen"]["strong_weeks_window"]
    ever_ids = tagged("evergreen")
    weekly: dict[str, list] = {vid: [None] * window for vid in ever_ids}
    weeks_tagged: dict[str, int] = {vid: 0 for vid in ever_ids}
    if score_date and ever_ids:
        d0 = date.fromisoformat(score_date)
        for k in range(window):
            day = d0 - timedelta(days=7 * k)
            lo, hi = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
            if k == 0:
                lo = hi = score_date
            for vid, o in conn.execute(
                    f"""SELECT video_id, x7 FROM video_scores
                        WHERE score_date BETWEEN ? AND ? AND video_id IN
                        (SELECT video_id FROM video_tags WHERE tag_date=? AND tag='evergreen')
                        ORDER BY ABS(julianday(score_date) - julianday(?)) DESC""",
                    (lo, hi, score_date, day.isoformat())):
                weekly[vid][k] = r2(o)   # nearest date written last
            for (vid,) in conn.execute(
                    """SELECT DISTINCT video_id FROM video_tags
                       WHERE tag='evergreen' AND tag_date BETWEEN ? AND ? AND video_id IN
                       (SELECT video_id FROM video_tags WHERE tag_date=? AND tag='evergreen')""",
                    (lo, hi, score_date)):
                weeks_tagged[vid] += 1

    # Days beating the channel's recent uploads: [beat, known] for the last 7 and 28 days.
    def days(vid: str) -> list:
        d = daily.get(vid) or (None,) * 7
        return [[d[3], d[4]], [d[5], d[6]]]

    ev_cols = list_cols + ["mb", "weeks", "w", "d7", "d28"]
    mb = lambda vid: MBASIS.get(sx.get(vid, {}).get("mbasis"))
    sizes["evergreen.json"] = write(out, "evergreen.json", {
        "cols": ev_cols,
        "rows": [list_row(vid, "evergreen") + [mb(vid), weeks_tagged[vid], weekly[vid], *days(vid)]
                 for vid in ever_ids]})
    sizes["strong_evergreen.json"] = write(out, "strong_evergreen.json", {
        "cols": ev_cols,
        "rows": [list_row(vid, "strong_evergreen") + [mb(vid), weeks_tagged.get(vid, 0),
                                                       weekly.get(vid, [None] * window), *days(vid)]
                 for vid in tagged("strong_evergreen")]})

    # Movers (section 7.6): any age; listed when it gained `min_gain_per_day` views a day
    # over any window. Gains per window and x the channel's recent uploads' gain.
    mv = settings["movers"]
    mv_cols = (["id", "c", "t", "p", "f", "v", "o", "n", "tag"] + [f"g{d}" for d in WINDOWS]
               + [f"x{d}" for d in WINDOWS] + ["sh", "d7"])
    mv_rows = []
    for vid, e in sx.items():
        if vid not in by_id:
            continue
        if not any(g is not None and g >= mv["min_gain_per_day"] * d for d, g in e["g"].items()):
            continue
        _, cid, title, pub, fmt, _, _ = by_id[vid]
        o, normal = scores[vid][:2]
        d = daily[vid]
        mv_rows.append([vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"),
                        latest_views.get(vid), r2(o), rnd(normal), top_tag(vid),
                        *(e["g"][w] for w in WINDOWS), *(r2(e["x"][w]) for w in WINDOWS),
                        None if d[1] is None else round(d[1], 3),
                        None if d[3] is None else [d[3], d[4]]])
    sizes["movers.json"] = write(out, "movers.json", {"cols": mv_cols, "rows": mv_rows})

    # -- channels ----------------------------------------------------------------
    now = datetime.now(timezone.utc)
    since_30 = (now - timedelta(days=30)).isoformat().replace("+00:00", "Z")
    tag_counts: dict[str, dict[str, int]] = {}
    for vid, t in tags.items():
        if vid in by_id:
            cid = by_id[vid][1]
            for tag in t:
                tag_counts.setdefault(cid, {}).setdefault(TAG[tag], 0)
                tag_counts[cid][TAG[tag]] += 1
    ch_cols = ["id", "name", "handle", "niche", "lang", "country", "thumb", "subs", "subs_7d",
               "videos", "uploads_30d", "last_upload", "T", "R", "E", "S", "P", "also", "status"]
    ch_rows = []
    for (cid, name, handle, niche, lang, country, thumb) in channel_rows:
        snaps = conn.execute("""SELECT snap_date, subscribers, video_count FROM channel_snapshots
                                WHERE channel_id=? ORDER BY snap_date DESC""", (cid,)).fetchall()
        subs = snaps[0][1] if snaps else None
        vcount = snaps[0][2] if snaps else None
        subs_7d = None
        if snaps:
            latest = date.fromisoformat(snaps[0][0])
            older = [s for s in snaps[1:] if (latest - date.fromisoformat(s[0])).days >= 6]
            if older and subs is not None and older[0][1] is not None:
                subs_7d = subs - older[0][1]
        uploads_30, last_up, promoted = conn.execute(
            """SELECT SUM(published_at >= ?), MAX(published_at), SUM(COALESCE(has_paid_promotion,0))
               FROM videos WHERE channel_id=? AND status='active'""", (since_30, cid)).fetchone()
        tc = tag_counts.get(cid, {})
        ch_rows.append([cid, name, handle, niche, lang, country, thumb, subs, subs_7d, vcount,
                        uploads_30 or 0, epoch(last_up), tc.get("T", 0), tc.get("R", 0),
                        tc.get("E", 0), tc.get("S", 0), promoted or 0, also.get(cid, []),
                        statuses.get(cid) or "active"])
    # channels.json is written after the link analysis: it carries Channelytics columns.

    # -- promoted (Phase 4b) and description links (Phase 4c) ---------------------
    # Videos whose creator ticked "includes paid promotion". Their link is the one
    # most likely to be the promotion (sponsor, then affiliate, short link ...),
    # falling back to the first link. The description itself is never published:
    # only the links and the line each one sits on.
    first = {vid: (link, dom) for vid, link, dom in conn.execute(
        "SELECT video_id, first_link, first_link_domain FROM videos WHERE has_paid_promotion=1")}
    promoted_ids = [vid for vid in first if vid in by_id]
    detail_ids = sorted(set(promoted_ids) | {vid for vid in tags if vid in by_id})

    ch_meta = {r[0]: (r[1], r[2]) for r in channel_rows}

    def desc_rows():
        for vid, cid, blob in conn.execute(
                "SELECT video_id, channel_id, description FROM videos WHERE description IS NOT NULL"):
            if vid not in by_id or cid not in ch_meta:
                continue
            _, _, title, pub, _, _, paid = by_id[vid]
            yield (vid, cid, ch_meta[cid][0], ch_meta[cid][1], db.unpack_text(blob),
                   latest_views.get(vid), epoch(pub), paid, title)

    analysis = links_mod.analyse(desc_rows(), set(detail_ids))
    video_owner = dict(conn.execute(
        "SELECT video_id, channel_id FROM videos JOIN channels USING (channel_id) WHERE active=1"))
    titles = {vid: r[2] for vid, r in by_id.items()}
    link_out = links_mod.write_site(analysis, out, ch_index, video_owner, titles, write,
                                  now=now.timestamp(), channels=ch_meta)
    sizes.update(link_out["sizes"])

    # -- Channelytics: channels/<id>.json, and its summary columns in channels.json --
    cx = channelytics.build(conn, out, write, tz=tz, channel_rows=channel_rows, videos=videos,
                            latest_views=latest_views, analysis=analysis, top_tag=top_tag,
                            outlier=lambda vid: r2(scores.get(vid, (None,))[0]))
    sizes[f"channels/*.json ({len(ch_rows)} files)"] = cx["size"]
    extra = ["joined", "v1", "v7", "v28", "sp90", "sp_last", "email"]
    for row in ch_rows:
        row.extend(cx["summary"][row[0]][k] for k in extra)
    sizes["channels.json"] = write(out, "channels.json", {"cols": ch_cols + extra, "rows": ch_rows})

    def video_links(vid: str) -> list:
        groups = analysis["per_video"].get(vid, [])
        return [[pos, g["type"], url, g["label"] if not key.startswith("yt:v:") else
                 titles.get(key[5:], g["label"]), int(g["short"]), g["sub"], g["line"]]
                for pos, (typ, key, cid, url) in groups
                for g in (analysis["occ"][(typ, key, cid, url)],)]

    def promo_link(vid: str) -> tuple:
        groups = [(pos, analysis["occ"][gk]) for pos, gk in analysis["per_video"].get(vid, [])]
        g = links_mod.best_link(groups)
        if g is None:
            link, dom = first.get(vid, (None, None))
            return link, dom, None, 0
        url = next(gk[3] for pos, gk in analysis["per_video"][vid] if analysis["occ"][gk] is g)
        return url, g["host"], g["type"], int(g["short"])

    pr_cols = ["id", "c", "t", "p", "f", "v", "g1", "g7", "vph", "o", "n", "tag", "link", "dom",
               "lt", "short"]
    pr_rows = []
    promo = {}
    for vid in promoted_ids:
        _, cid, title, pub, fmt, _, _ = by_id[vid]
        o, normal, g1, g7, vph = scores.get(vid, (None, None, None, None, None))
        promo[vid] = promo_link(vid)
        pr_rows.append([vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"),
                        latest_views.get(vid), g1, g7, r2(vph), r2(o), rnd(normal),
                        top_tag(vid), *promo[vid]])
    sizes["promoted.json"] = write(out, "promoted.json", {"cols": pr_cols, "rows": pr_rows})

    # -- video detail files (Phase 4b): tagged and promoted videos ---------------
    vdir = out / "videos"
    if vdir.exists():
        shutil.rmtree(vdir)          # no stale files for videos no longer listed
    vdir.mkdir(parents=True)
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS detail_ids (video_id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM detail_ids")
    conn.executemany("INSERT INTO detail_ids VALUES (?)", [(v,) for v in detail_ids])
    series: dict[str, list] = {vid: [] for vid in detail_ids}
    for vid, ts, views, likes, comments in conn.execute("""
            SELECT s.video_id, s.snap_time, s.views, s.likes, s.comments
            FROM video_snapshots s JOIN detail_ids d USING (video_id)
            ORDER BY s.video_id, s.snap_time"""):
        series[vid].append([epoch(ts), views, likes, comments])
    detail_bytes = 0
    for vid in detail_ids:
        _, cid, title, pub, fmt, live, paid = by_id[vid]
        o, normal, g1, g7, vph = scores.get(vid, (None, None, None, None, None))
        e = sx.get(vid, {})
        link, dom, lt, short = promo.get(vid) or (*first.get(vid, (None, None)), None, 0)
        detail_bytes += write(vdir, f"{vid}.json", {
            "id": vid, "c": ch_index[cid], "t": title, "p": epoch(pub), "f": FORMAT.get(fmt, "L"),
            "live": live, "paid": bool(paid), "link": link, "dom": dom, "lt": lt, "tag": top_tag(vid),
            "o": r2(o), "n": rnd(normal), "np": e.get("n_prev"), "sh": r2(e.get("shape")),
            "ex": rnd(e.get("expected")), "g1": g1, "g7": g7, "vph": r2(vph),
            "x7": r2(e.get("x", {}).get(7)), "mb": MBASIS.get(e.get("mbasis")),
            "s": series[vid],           # [time, views, likes, comments], last 28 days
            "links": video_links(vid)})  # [pos, type, url, label, short, sub, line]
    sizes[f"videos/*.json ({len(detail_ids)} files)"] = detail_bytes

    # -- meta -------------------------------------------------------------------
    def daily_tags() -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for d, tag, n in conn.execute("SELECT tag_date, tag, COUNT(*) FROM video_tags GROUP BY 1, 2"):
            out.setdefault(d, {})[tag] = n
        return out

    run = conn.execute("""SELECT finished_at, quota_used, quota_stopped FROM runs
                          WHERE finished_at IS NOT NULL ORDER BY run_id DESC LIMIT 1""").fetchone()
    as_of = (datetime.fromisoformat(run[0].replace("Z", "+00:00")) if run else now).astimezone(tz)
    counts = {name: sum(1 for t in tags.values() if tag in t)
              for tag, name in (("trending", "trending"), ("rising", "rising"),
                                ("evergreen", "evergreen"), ("strong_evergreen", "strong_evergreen"))}
    # The menu counts per channel and format, so the site can add up any choice of niches.
    per_channel: dict[str, dict[str, dict[int, int]]] = {}

    def add_count(name: str, c: int, f: str) -> None:
        by = per_channel.setdefault(name, {"L": {}, "S": {}})[f]
        by[c] = by.get(c, 0) + 1

    for vid, t in tags.items():
        if vid in by_id:
            for tag in t:
                add_count(tag, ch_index[by_id[vid][1]], FORMAT.get(by_id[vid][4], "L"))
    for name, list_rows in (("promoted", pr_rows), ("movers", mv_rows)):
        for r in list_rows:
            add_count(name, r[1], r[4])

    meta = {
        "data_as_of": as_of.replace(microsecond=0).isoformat(),
        "score_date": score_date,
        "channels": len(ch_rows),
        "videos": len(rows_all),
        "videos_long": sum(1 for r in rows_all if r[4] == "L"),
        "videos_short": sum(1 for r in rows_all if r[4] == "S"),
        "snapshot_days": conn.execute(
            "SELECT COUNT(DISTINCT substr(snap_time, 1, 10)) FROM video_snapshots").fetchone()[0],
        "quota_used": run[1] if run else None,
        "quota_stopped": bool(run[2]) if run else False,
        "counts": {**counts, "promoted": len(pr_rows), "movers": len(mv_rows)},
        # The same counts split Long (L) / Shorts (S): the menu shows the chosen format's.
        "counts_f": {
            **{name: {f: sum(1 for vid, t in tags.items() if tag in t and vid in by_id
                             and FORMAT.get(by_id[vid][4], "L") == f) for f in "LS"}
               for tag, name in (("trending", "trending"), ("rising", "rising"),
                                 ("evergreen", "evergreen"), ("strong_evergreen", "strong_evergreen"))},
            "promoted": {f: sum(1 for r in pr_rows if r[4] == f) for f in "LS"},
            "movers": {f: sum(1 for r in mv_rows if r[4] == f) for f in "LS"},
        },
        "counts_c": per_channel,        # list -> format -> {channel row: videos}
        "links": link_out["counts"],
        "niches": niches,
        "links_n": link_masks(link_out["channels"], [dict(zip(ch_cols, r)) for r in ch_rows], niches)
        if niches else {},
        # Run history for the Channels page: the last 14 runs, and tag counts per day.
        "runs": [[epoch(r[0]), epoch(r[1]), r[2], r[3], r[4]] for r in conn.execute(
            """SELECT started_at, finished_at, quota_used, quota_stopped, notes FROM runs
               ORDER BY run_id DESC LIMIT 14""")],
        "daily": [[d, *[n.get(t, 0) for t in TAG]] for d, n in sorted(daily_tags().items(), reverse=True)[:14]],
        "thresholds": {
            "trending": settings["trending"]["ratio_min"],
            "rising": settings["rising"]["ratio_min"],
            "evergreen": settings["evergreen"]["ratio_min"],
            "trending_max_age_days": settings["trending"]["max_age_days"],
            "trending_min_views": settings["trending"]["min_views"],
            "trending_skip_zero_gain": bool(settings["trending"].get("skip_zero_gain")),
            "rising_max_age_days": settings["rising"]["age_days"][1],
            "rising_recent_share": settings["rising"]["min_recent_share"],
            "rising_min_gain": settings["rising"]["min_gain_7d"],
            "evergreen_min_age_days": settings["evergreen"]["min_age_days"],
            "evergreen_min_gain": settings["evergreen"]["min_gain_7d"],
            "outlier_sample": settings["outlier"]["sample"],
            "outlier_min_prev": settings["outlier"]["min_prev"],
            "shape_max_days": settings["outlier"]["shape_max_days"],
            "daily_beat_min": settings["evergreen"]["daily_beat_min"],
            "daily_window": settings["evergreen"]["daily_window"],
            "strong_beat_min": settings["evergreen"]["strong_beat_min"],
            "strong_window_days": settings["evergreen"]["strong_window_days"],
            "movers_min_gain_per_day": mv["min_gain_per_day"],
            "movers_old_days": mv["old_age_days"],
            "movers_windows": list(WINDOWS),
        },
        # Today's age shape (section 7.7): band -> typical views / normal, per format.
        "shape": {f: [r2(x) for (x,) in conn.execute(
            "SELECT used_ratio FROM shape WHERE computed_on=? AND format=? ORDER BY age_band",
            (score_date, f))] for f in ("long", "short")},
    }
    sizes["meta.json"] = write(out, "meta.json", meta)
    return {"sizes": sizes, "counts": {**counts, "promoted": len(pr_rows), "movers": len(mv_rows)},
            "videos": len(rows_all), "score_date": score_date}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Write the site JSON")
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "data")
    args = parser.parse_args()
    conn = db.connect()
    result = build(conn, load_settings(), args.out)
    log(f"Site data for {result['score_date']}: {result['videos']} videos; "
        + ", ".join(f"{k} {v}" for k, v in result["counts"].items()))
    for name, size in sorted(result["sizes"].items()):
        log(f"  {name:24} {size / 1024:8.0f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
