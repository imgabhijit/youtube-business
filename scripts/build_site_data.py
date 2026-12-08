"""Step K: write the site's JSON (roadmap sections 9 and 7.5) into site/data/.

Files (each list is {"cols": [...], "rows": [[...], ...]} to keep them small):
    meta.json              run time, quota, counts, thresholds for near-misses
    channels.json          all channels with stats, tag counts and Channelytics summary
    channels/<id>.json     Channelytics: one file per channel (scripts/channelytics.py)
    trending.json          videos tagged trending today
    rising.json            videos tagged rising today
    evergreen.json         videos tagged evergreen today (+ weeks tagged of 4)
    strong_evergreen.json  videos tagged strong evergreen (+ the 4 weekly scores)
    all_videos.json        every tracked video, compact
    promoted.json          paid-promotion videos with their most likely promotion link
    videos/<id>.json       detail for tagged and promoted videos: 28-day snapshot series
                           and every link in the description, typed
    links/<type>.json      Phase 4c: one row per site, profile or linked video, per type
    links/<type>-<n>.json  the links behind those rows (one per channel and URL), loaded on click

Videos refer to their channel by its row number in channels.json ("c").
Codes used in the JSON: format L/S (long/short); basis c/b/s/o (channel_norm,
channel_baseline, subs_fallback, old_catalogue); tag T/R/E/S (trending, rising, evergreen,
strong evergreen). Thumbnails are not stored: the API's URL is
https://i.ytimg.com/vi/<id>/mqdefault.jpg and the site builds it from the ID.

Usage:
    python scripts/build_site_data.py [--out site/data]
"""

from __future__ import annotations

import argparse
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
BASIS = {"channel_norm": "c", "channel_baseline": "b", "subs_fallback": "s", "old_catalogue": "o"}
TAG = {"trending": "T", "rising": "R", "evergreen": "E", "strong_evergreen": "S"}
TAG_RANK = {"S": 4, "E": 3, "R": 2, "T": 1}


def epoch(ts: str | None) -> int | None:
    if not ts:
        return None
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())


def r2(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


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

    # -- latest views per video ---------------------------------------------
    latest_views: dict[str, int] = {}
    for vid, views in conn.execute("""
            SELECT s.video_id, s.views FROM video_snapshots s
            JOIN (SELECT video_id, MAX(snap_time) t FROM video_snapshots GROUP BY video_id) m
              ON m.video_id = s.video_id AND m.t = s.snap_time"""):
        latest_views[vid] = views

    # -- today's scores and tags ----------------------------------------------
    scores: dict[str, tuple] = {}
    if score_date:
        for vid, o, basis, g1, g7, vph in conn.execute(
                "SELECT video_id, outlier, basis, g1, g7, vph FROM video_scores WHERE score_date=?",
                (score_date,)):
            scores[vid] = (o, basis, g1, g7, vph)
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
    cols_all = ["id", "c", "t", "p", "f", "v", "g1", "g7", "o", "b", "tag"]
    rows_all = []
    for vid, cid, title, pub, fmt, live, _ in videos:
        o, basis, g1, g7, _vph = scores.get(vid, (None, None, None, None, None))
        rows_all.append([vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"),
                         latest_views.get(vid), g1, g7, r2(o), BASIS.get(basis), top_tag(vid)])
    sizes["all_videos.json"] = write(out, "all_videos.json", {"cols": cols_all, "rows": rows_all})

    # -- tag lists ----------------------------------------------------------------
    by_id = {r[0]: r for r in videos}
    list_cols = ["id", "c", "t", "p", "f", "v", "g1", "g7", "vph", "o", "b", "gain"]

    def list_row(vid: str, tag: str) -> list:
        _, cid, title, pub, fmt, _, _ = by_id[vid]
        o, basis, g1, g7, vph = scores.get(vid, (None, None, None, None, None))
        ratio, gain, tbasis = tags[vid][tag]
        return [vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"), latest_views.get(vid),
                g1, g7, r2(vph), r2(ratio), BASIS.get(tbasis), gain]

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
                    f"""SELECT video_id, outlier FROM video_scores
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

    ev_cols = list_cols + ["weeks", "w"]
    sizes["evergreen.json"] = write(out, "evergreen.json", {
        "cols": ev_cols,
        "rows": [list_row(vid, "evergreen") + [weeks_tagged[vid], weekly[vid]] for vid in ever_ids]})
    sizes["strong_evergreen.json"] = write(out, "strong_evergreen.json", {
        "cols": ev_cols,
        "rows": [list_row(vid, "strong_evergreen") + [weeks_tagged.get(vid, 0),
                                                       weekly.get(vid, [None] * window)]
                 for vid in tagged("strong_evergreen")]})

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
               "videos", "uploads_30d", "last_upload", "T", "R", "E", "S", "P"]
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
                        tc.get("E", 0), tc.get("S", 0), promoted or 0])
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
    video_owner = dict(conn.execute("SELECT video_id, channel_id FROM videos"))
    titles = {vid: r[2] for vid, r in by_id.items()}
    link_out = links_mod.write_site(analysis, out, ch_index, video_owner, titles, write,
                                  now=now.timestamp(), channels=ch_meta)
    sizes.update(link_out["sizes"])

    # -- Channelytics: channels/<id>.json, and its summary columns in channels.json --
    cx = channelytics.build(conn, out, write, tz=tz, channel_rows=channel_rows, videos=videos,
                            latest_views=latest_views, analysis=analysis, top_tag=top_tag)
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

    pr_cols = ["id", "c", "t", "p", "f", "v", "g1", "g7", "vph", "o", "b", "tag", "link", "dom",
               "lt", "short"]
    pr_rows = []
    promo = {}
    for vid in promoted_ids:
        _, cid, title, pub, fmt, _, _ = by_id[vid]
        o, basis, g1, g7, vph = scores.get(vid, (None, None, None, None, None))
        promo[vid] = promo_link(vid)
        pr_rows.append([vid, ch_index[cid], title, epoch(pub), FORMAT.get(fmt, "L"),
                        latest_views.get(vid), g1, g7, r2(vph), r2(o), BASIS.get(basis),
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
        o, basis, g1, g7, vph = scores.get(vid, (None, None, None, None, None))
        link, dom, lt, short = promo.get(vid) or (*first.get(vid, (None, None)), None, 0)
        detail_bytes += write(vdir, f"{vid}.json", {
            "id": vid, "c": ch_index[cid], "t": title, "p": epoch(pub), "f": FORMAT.get(fmt, "L"),
            "live": live, "paid": bool(paid), "link": link, "dom": dom, "lt": lt, "tag": top_tag(vid),
            "o": r2(o), "b": BASIS.get(basis), "g1": g1, "g7": g7, "vph": r2(vph),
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
        "counts": {**counts, "promoted": len(pr_rows)},
        "links": link_out["counts"],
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
            "rising_max_age_days": settings["rising"]["age_days"][1],
        },
    }
    sizes["meta.json"] = write(out, "meta.json", meta)
    return {"sizes": sizes, "counts": {**counts, "promoted": len(pr_rows)},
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
