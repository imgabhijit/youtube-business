"""Fetch step of the daily pipeline (roadmap section 4).

Steps B-I: sync channels with config/channels.csv (removed channels are no
longer tracked or shown; their stored data is kept), refresh channel stats and About text daily, backfill every uploads
playlist (resumable), check for new uploads, fetch details plus a first snapshot
for new videos, snapshot every tracked video daily, drop videos missing 2 days in
a row, and purge statistics older than snapshot_retention_days (29).

Usage:
    python scripts/fetch.py            # run (continues an unfinished backfill)
    python scripts/fetch.py --status   # print database counts, no API calls
    python scripts/fetch.py --check    # health check after a run: exit 1 if the quota ran
                                       # out or many videos have no snapshot today
"""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

import db
import youtube as yt_mod
from youtube import QuotaStop, YouTube, as_int, chunks

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "config" / "channels.csv"
SETTINGS_PATH = ROOT / "config" / "settings.yaml"


def load_settings() -> dict:
    with SETTINGS_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def local_date(settings: dict) -> str:
    return datetime.now(ZoneInfo(settings["timezone"])).date().isoformat()


def log(msg: str) -> None:
    print(msg, flush=True)


# -- channels ---------------------------------------------------------------

def blocked_channels() -> set[str]:
    """Channel IDs that must never be added (blocked_channels.csv beside the channel list)."""
    path = CSV_PATH.parent / "blocked_channels.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8", newline="") as f:
        return {r["channel_id"] for r in csv.DictReader(f)}


def sync_channels(conn: sqlite3.Connection) -> int:
    """Make the channels table match the CSV.

    Upserts identity columns (stats go elsewhere) and the channel's niches: `niche` is
    the main one, `niche_also` an optional second. A channel no longer in the CSV is set
    to active=0: it is not fetched or shown any more, but its stored data stays. Channels
    in blocked_channels.csv (beside the CSV) are never added.
    """
    with CSV_PATH.open(encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("channel_id")]
    if not rows:
        raise SystemExit(f"{CSV_PATH} has no channels with a channel_id; refusing to "
                         "delete every channel. Check the file.")
    blocked = blocked_channels()
    for r in rows:
        if r["channel_id"] in blocked:
            log(f"Channel skipped, it is on the blocked list: {r['name']} ({r['channel_id']})")
    rows = [r for r in rows if r["channel_id"] not in blocked]
    keep = {r["channel_id"] for r in rows}
    removed = [(cid, name) for cid, name in
               conn.execute("SELECT channel_id, name FROM channels WHERE active=1") if cid not in keep]
    for cid, name in removed:
        n = conn.execute("SELECT COUNT(*) FROM videos WHERE channel_id=?", (cid,)).fetchone()[0]
        conn.execute("UPDATE channels SET active=0 WHERE channel_id=?", (cid,))
        log(f"Channel removed from CSV: {name} ({cid}); no longer tracked, its {n} videos are kept.")
    for r in rows:
        uploads = r.get("uploads_playlist_id") or "UU" + r["channel_id"][2:]
        conn.execute("""
            INSERT INTO channels (channel_id, name, handle, niche, language, country,
                                  uploads_playlist_id, status, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(channel_id) DO UPDATE SET
                name=excluded.name, handle=excluded.handle, niche=excluded.niche,
                language=excluded.language, country=excluded.country,
                uploads_playlist_id=excluded.uploads_playlist_id, status=excluded.status, active=1
        """, (r["channel_id"], r["name"], r["handle"], r["niche"], r["language"],
              r["country"], uploads, r.get("status") or "active"))
        conn.execute("DELETE FROM channel_niches WHERE channel_id=?", (r["channel_id"],))
        for niche, is_main in ((r["niche"], 1), (r.get("niche_also"), 0)):
            if niche:
                conn.execute("INSERT OR IGNORE INTO channel_niches VALUES (?, ?, ?)",
                             (r["channel_id"], niche, is_main))
    conn.commit()
    return len(rows)


def refresh_channel_stats(conn: sqlite3.Connection, yt: YouTube, settings: dict) -> int:
    """channels.list for every active channel, if the last refresh is due (daily), or a
    channel has no About text yet (the first run after the v3 migration, a new channel)."""
    last = conn.execute("SELECT MAX(snap_date) FROM channel_snapshots").fetchone()[0]
    today = local_date(settings)
    no_about = conn.execute(
        "SELECT COUNT(*) FROM channels WHERE active=1 AND description IS NULL").fetchone()[0]
    if last and not no_about:
        age = (datetime.fromisoformat(today) - datetime.fromisoformat(last)).days
        if age < settings["channel_refresh_days"]:
            log(f"Channel stats: fresh (last {last}), skipped.")
            return 0
    ids = [r[0] for r in conn.execute("SELECT channel_id FROM channels WHERE active=1")]
    items = yt.channels(ids)
    for it in items:
        sn, st = it.get("snippet", {}), it.get("statistics", {})
        uploads = it.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        conn.execute("""UPDATE channels SET thumbnail_url=?,
                        uploads_playlist_id=COALESCE(?, uploads_playlist_id),
                        description=?, published_at=COALESCE(?, published_at)
                        WHERE channel_id=?""",
                     (yt_mod.best_thumbnail(sn.get("thumbnails")), uploads,
                      sn.get("description") or "", sn.get("publishedAt"), it["id"]))
        conn.execute("""INSERT OR REPLACE INTO channel_snapshots
                        (channel_id, snap_date, subscribers, video_count, view_count)
                        VALUES (?, ?, ?, ?, ?)""",
                     (it["id"], today, as_int(st.get("subscriberCount")),
                      as_int(st.get("videoCount")), as_int(st.get("viewCount"))))
    conn.commit()
    missing = set(ids) - {it["id"] for it in items}
    log(f"Channel stats: refreshed {len(items)} channels.")
    for cid in sorted(missing):
        log(f"  WARNING: channel {cid} not returned by the API")
    return len(items)


# -- backfill: uploads playlists --------------------------------------------

class LiveQueue:
    """Iterator over a list that can be appended to after it has run empty."""

    def __init__(self, items: list):
        self.items = items

    def __iter__(self):
        return self

    def __next__(self):
        if not self.items:
            raise StopIteration
        return self.items.pop()

    def append(self, item) -> None:
        self.items.append(item)


def backfill_playlists(conn: sqlite3.Connection, yt: YouTube) -> None:
    """Read every page of every uploads playlist. Progress is saved after each page."""
    conn.execute("""INSERT OR IGNORE INTO backfill_state (channel_id)
                    SELECT channel_id FROM channels WHERE active=1""")
    conn.commit()
    pending = conn.execute("""
        SELECT b.channel_id, c.uploads_playlist_id, b.page_token
        FROM backfill_state b JOIN channels c USING (channel_id)
        WHERE b.done=0 AND c.active=1""").fetchall()
    if not pending:
        log("Backfill playlists: complete.")
        return
    log(f"Backfill playlists: {len(pending)} channels to read.")

    # Jobs are single pages; finishing a page queues the channel's next page.
    # A plain iterator (not a generator) so it can be empty now and refilled later.
    queue = LiveQueue([tuple(r) for r in pending])

    def fetch(job):
        _, playlist_id, token = job
        return yt.playlist_page(playlist_id, token)

    pages = 0
    channels_done = 0
    for (channel_id, playlist_id, _), (items, next_token) in yt.run_parallel(fetch, queue):
        rows = [(it["contentDetails"]["videoId"], channel_id,
                 it["contentDetails"].get("videoPublishedAt"))
                for it in items if it.get("contentDetails", {}).get("videoId")]
        conn.executemany("""INSERT OR IGNORE INTO videos (video_id, channel_id, published_at)
                            VALUES (?, ?, ?)""", rows)
        conn.execute("""UPDATE backfill_state SET page_token=?, pages_read=pages_read+1,
                        done=?, updated_at=? WHERE channel_id=?""",
                     (next_token, 0 if next_token else 1, utc_now(), channel_id))
        conn.commit()
        pages += 1
        if next_token:
            queue.append((channel_id, playlist_id, next_token))
        else:
            channels_done += 1
        if pages % 200 == 0:
            log(f"  {pages} pages read, {channels_done} channels finished, "
                f"{yt.units} units used")
    log(f"Backfill playlists: {pages} pages read, {channels_done} channels finished.")


# -- video details + first snapshot -----------------------------------------

def keep_full_description(paid: bool, settings: dict) -> bool:
    """description_storage: 'all' keeps every description, 'promoted' only paid-promotion ones."""
    mode = settings.get("description_storage", "all")
    if mode not in ("all", "promoted"):
        raise SystemExit(f"settings.yaml: description_storage must be 'all' or 'promoted', not {mode!r}")
    return mode == "all" or paid


def store_video(conn: sqlite3.Connection, item: dict, snap_time: str, settings: dict) -> None:
    sn = item.get("snippet", {})
    st = item.get("statistics", {})
    duration = yt_mod.parse_duration(item.get("contentDetails", {}).get("duration"))
    description = sn.get("description") or ""
    link, domain = yt_mod.first_link(description)
    paid = item.get("paidProductPlacementDetails", {}).get("hasPaidProductPlacement")
    new_hash = yt_mod.text_hash(description)
    keep = keep_full_description(bool(paid), settings)
    # The first link and the hash are always kept; the full text only if the setting
    # says so. An unchanged description (same hash) is not rewritten.
    conn.execute("""
        UPDATE videos SET title=:title, published_at=COALESCE(:published, published_at),
            duration_s=:duration, format=:format, live_state=:live, thumbnail_url=:thumb,
            status='active', missing_days=0, last_seen=:seen,
            description = CASE
                WHEN :keep = 0 THEN NULL
                WHEN description_hash IS :hash AND description IS NOT NULL THEN description
                ELSE :blob END,
            description_hash=:hash, has_paid_promotion=:paid,
            first_link=:link, first_link_domain=:domain
        WHERE video_id=:id""", {
            "title": sn.get("title"), "published": sn.get("publishedAt"),
            "duration": duration,
            "format": yt_mod.video_format(duration, settings["short_max_seconds"]),
            "live": yt_mod.live_state(item),
            "thumb": yt_mod.best_thumbnail(sn.get("thumbnails")), "seen": snap_time,
            "keep": int(keep), "hash": new_hash,
            "blob": db.pack_text(description) if keep else None,
            "paid": None if paid is None else int(bool(paid)),
            "link": link, "domain": domain, "id": item["id"]})
    conn.execute("""INSERT OR REPLACE INTO video_snapshots
                    (video_id, snap_time, views, likes, comments) VALUES (?, ?, ?, ?, ?)""",
                 (item["id"], snap_time, as_int(st.get("viewCount")),
                  as_int(st.get("likeCount")), as_int(st.get("commentCount"))))


def fetch_new_video_details(conn: sqlite3.Connection, yt: YouTube, settings: dict) -> None:
    """videos.list for every video without details yet (last_seen IS NULL)."""
    ids = [r[0] for r in conn.execute(
        "SELECT video_id FROM videos JOIN channels USING (channel_id) "
        "WHERE last_seen IS NULL AND active=1 ORDER BY channel_id, video_id")]
    if not ids:
        log("Video details: none pending.")
        return
    log(f"Video details: {len(ids)} videos in {-(-len(ids) // 50)} calls.")
    stored = removed = calls = 0
    for batch, items in yt.run_parallel(yt.videos, chunks(ids, 50)):
        snap_time = utc_now()
        for it in items:
            store_video(conn, it, snap_time, settings)
        # Not returned: private, deleted or otherwise unavailable. Never tracked.
        gone = set(batch) - {it["id"] for it in items}
        conn.executemany("DELETE FROM videos WHERE video_id=?", [(v,) for v in gone])
        conn.commit()
        stored += len(items)
        removed += len(gone)
        calls += 1
        if calls % 200 == 0:
            log(f"  {stored} videos stored, {yt.units} units used")
    log(f"Video details: {stored} stored with a first snapshot, "
        f"{removed} unavailable (private or deleted) removed.")


def apply_description_storage(conn: sqlite3.Connection, settings: dict) -> None:
    """If the setting is 'promoted', drop full text already stored for other videos."""
    keep_full_description(False, settings)  # validates the setting
    if settings.get("description_storage", "all") == "promoted":
        n = conn.execute("""UPDATE videos SET description=NULL WHERE description IS NOT NULL
                            AND COALESCE(has_paid_promotion, 0)=0""").rowcount
        conn.commit()
        if n:
            log(f"Descriptions: removed full text of {n} non-promoted videos "
                "(description_storage: promoted). Run `python scripts/db.py vacuum` "
                "to shrink the file.")


# -- daily: new uploads, snapshot, drop, purge (Phase 2) -----------------------

def check_new_uploads(conn: sqlite3.Connection, yt: YouTube) -> int:
    """Page 1 (latest 50) of each backfilled channel's uploads playlist: 1 unit per channel.

    New video IDs are inserted with last_seen NULL, so fetch_new_video_details gives
    them details and a first snapshot in the same run.
    """
    channels = conn.execute("""
        SELECT c.channel_id, c.uploads_playlist_id FROM channels c
        JOIN backfill_state b USING (channel_id)
        WHERE c.active=1 AND b.done=1""").fetchall()
    if not channels:
        return 0
    new = 0
    for (channel_id, _), (items, _) in yt.run_parallel(
            lambda ch: yt.playlist_page(ch[1]), [tuple(c) for c in channels]):
        for it in items:
            cd = it.get("contentDetails", {})
            if cd.get("videoId"):
                new += conn.execute("""INSERT OR IGNORE INTO videos
                                       (video_id, channel_id, published_at) VALUES (?, ?, ?)""",
                                    (cd["videoId"], channel_id,
                                     cd.get("videoPublishedAt"))).rowcount
        conn.commit()
    log(f"New uploads: checked {len(channels)} channels, {new} new videos found.")
    return new


def snapshot_all(conn: sqlite3.Connection, yt: YouTube, settings: dict) -> None:
    """Daily snapshot of every tracked video (videos.list, 50 per call).

    Refreshes metadata too (title, thumbnail, description, promotion flag). A
    video snapshotted less than `snapshot_min_hours` ago is skipped, so a second
    run on the same day costs nothing and the oldest are done first if a run is
    cut short. A video not returned is marked gone; after `drop.missing_days`
    misses in a row it is deleted with all its data.
    """
    cutoff = (datetime.now(timezone.utc)
              - timedelta(hours=settings.get("snapshot_min_hours", 20)))
    cutoff_s = cutoff.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    ids = [r[0] for r in conn.execute("""
        SELECT v.video_id FROM videos v JOIN channels c USING (channel_id)
        WHERE c.active=1 AND v.last_seen IS NOT NULL AND v.last_seen < ?
        ORDER BY v.last_seen, v.video_id""", (cutoff_s,))]
    if not ids:
        log("Daily snapshot: all videos already snapshotted recently.")
        return
    log(f"Daily snapshot: {len(ids)} videos in {-(-len(ids) // 50)} calls.")
    drop_after = settings["drop"]["missing_days"]
    stored = missing = dropped = calls = 0
    for batch, items in yt.run_parallel(yt.videos, chunks(ids, 50)):
        snap_time = utc_now()
        for it in items:
            store_video(conn, it, snap_time, settings)
        for vid in set(batch) - {it["id"] for it in items}:
            conn.execute("""UPDATE videos SET missing_days=missing_days+1, status='gone'
                            WHERE video_id=?""", (vid,))
            missing += 1
            n = conn.execute("SELECT missing_days FROM videos WHERE video_id=?",
                             (vid,)).fetchone()[0]
            if n >= drop_after:
                conn.execute("DELETE FROM videos WHERE video_id=?", (vid,))
                dropped += 1
        conn.commit()
        stored += len(items)
        calls += 1
        if calls % 300 == 0:
            log(f"  {stored} snapshots, {yt.units} units used")
    log(f"Daily snapshot: {stored} stored, {missing} missing "
        f"({dropped} dropped after {drop_after} missing days).")


def purge(conn: sqlite3.Connection, settings: dict) -> None:
    """Delete statistics older than snapshot_retention_days (YouTube's 30-day limit)."""
    days = settings["snapshot_retention_days"]
    cutoff_time = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0)
    cutoff_ts = cutoff_time.isoformat().replace("+00:00", "Z")
    cutoff_date = (datetime.fromisoformat(local_date(settings)) - timedelta(days=days)).date().isoformat()
    counts = {
        "video_snapshots": conn.execute(
            "DELETE FROM video_snapshots WHERE snap_time < ?", (cutoff_ts,)).rowcount,
        "video_scores": conn.execute(
            "DELETE FROM video_scores WHERE score_date < ?", (cutoff_date,)).rowcount,
        "video_tags": conn.execute(
            "DELETE FROM video_tags WHERE tag_date < ?", (cutoff_date,)).rowcount,
        "channel_snapshots": conn.execute(
            "DELETE FROM channel_snapshots WHERE snap_date < ?", (cutoff_date,)).rowcount,
    }
    conn.commit()
    log(f"Purge (older than {days} days): "
        + ", ".join(f"{k} {v}" for k, v in counts.items()))


def health(conn: sqlite3.Connection, now: datetime | None = None) -> list[str]:
    """Problems with the latest run, for the workflow's failure alert (empty = healthy).

    - the run stopped at the quota guard (YouTube quota exhausted), or
    - more than 2% of active videos have no snapshot in the last 26 hours.
    """
    problems = []
    run = conn.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
    if run is None:
        return ["no run recorded"]
    if run["quota_stopped"]:
        problems.append(f"run #{run['run_id']} stopped at the quota guard after {run['quota_used']} units: "
                        f"{run['notes'] or 'quota exhausted'}")
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=26)).isoformat().replace("+00:00", "Z")
    active = conn.execute("""SELECT COUNT(*) FROM videos v JOIN channels c USING (channel_id)
                             WHERE c.active=1 AND v.status='active' AND v.last_seen IS NOT NULL""").fetchone()[0]
    fresh = conn.execute("""SELECT COUNT(DISTINCT s.video_id) FROM video_snapshots s
                            JOIN videos v USING (video_id) JOIN channels c USING (channel_id)
                            WHERE c.active=1 AND v.status='active' AND s.snap_time >= ?""", (since,)).fetchone()[0]
    missing = active - fresh
    if active and missing > 0.02 * active:
        problems.append(f"{missing:,} of {active:,} videos have no snapshot in the last 26 hours")
    return problems


# -- run --------------------------------------------------------------------

def status(conn: sqlite3.Connection) -> None:
    q = lambda sql: conn.execute(sql).fetchone()[0]
    log(f"Database: {db.db_path()}")
    log(f"Channels: {q('SELECT COUNT(*) FROM channels WHERE active=1')} active, "
        f"{q('SELECT COUNT(DISTINCT channel_id) FROM channel_snapshots')} with stats")
    total_bf = q("SELECT COUNT(*) FROM backfill_state")
    done_bf = q("SELECT COUNT(*) FROM backfill_state WHERE done=1")
    log(f"Backfill: {done_bf} of {total_bf} channel playlists fully read")
    log(f"Videos: {q('SELECT COUNT(*) FROM videos')} total, "
        f"{q('SELECT COUNT(*) FROM videos WHERE last_seen IS NOT NULL')} with details, "
        f"{q('SELECT COUNT(*) FROM videos WHERE last_seen IS NULL')} pending details")
    for fmt, n in conn.execute(
            "SELECT format, COUNT(*) FROM videos WHERE format IS NOT NULL GROUP BY format"):
        log(f"  {fmt}: {n}")
    log(f"Snapshots: {q('SELECT COUNT(*) FROM video_snapshots')} "
        f"({q('SELECT COUNT(DISTINCT video_id) FROM video_snapshots')} videos)")
    log(f"Paid promotion flagged: {q('SELECT COUNT(*) FROM videos WHERE has_paid_promotion=1')}")
    log(f"Descriptions: {q('SELECT COUNT(*) FROM videos WHERE description IS NOT NULL')} "
        f"full texts stored, {q('SELECT COUNT(*) FROM videos WHERE first_link IS NOT NULL')} "
        f"first links")
    if db.db_path().exists():
        log(f"Database size: {db.db_path().stat().st_size / 1e6:.0f} MB")
    log("Recent runs (quota log):")
    for r in conn.execute("""SELECT run_id, started_at, finished_at, quota_used,
                             quota_stopped, notes FROM runs ORDER BY run_id DESC LIMIT 5"""):
        flag = " STOPPED AT QUOTA GUARD" if r["quota_stopped"] else ""
        log(f"  #{r['run_id']} {r['started_at']}  {r['quota_used']} units{flag}"
            f"{'  ' + r['notes'] if r['notes'] else ''}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Radar fetch step")
    parser.add_argument("--status", action="store_true", help="print counts, no API calls")
    parser.add_argument("--check", action="store_true",
                        help="health check of the latest run, no API calls; exit 1 on a problem")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    conn = db.connect()
    if args.status:
        status(conn)
        return 0
    if args.check:
        problems = health(conn)
        for p in problems:
            print(f"::error::{p}", flush=True)
        if not problems:
            log("Health check: the latest run finished and every video has a fresh snapshot.")
        return 1 if problems else 0

    settings = load_settings()
    yt = YouTube(yt_mod.load_api_key(), quota_stop_at=settings["quota_stop_at"])
    run_id = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (utc_now(),)).lastrowid
    conn.commit()
    stopped = False
    notes = ""
    try:
        apply_description_storage(conn, settings)
        log(f"Channels in CSV: {sync_channels(conn)}")
        refresh_channel_stats(conn, yt, settings)   # weekly
        backfill_playlists(conn, yt)                # until every playlist is read
        check_new_uploads(conn, yt)                 # daily, 1 unit per channel
        fetch_new_video_details(conn, yt, settings) # new videos: details + first snapshot
        snapshot_all(conn, yt, settings)            # daily snapshot, drop missing
    except QuotaStop as e:
        stopped, notes = True, str(e)
        log(f"Stopped: {e}. The next run continues where this one left off.")
    finally:
        conn.execute("""UPDATE runs SET finished_at=?, quota_used=?, quota_stopped=?, notes=?
                        WHERE run_id=?""", (utc_now(), yt.units, int(stopped), notes, run_id))
        conn.commit()
        log(f"Quota used this run: {yt.units} units.")
    purge(conn, settings)  # always, even after a quota stop: the 28-day limit is a policy
    status(conn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
