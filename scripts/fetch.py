"""Fetch step of the daily pipeline (roadmap section 4).

Phase 1 covers: load channels from config/channels.csv, refresh channel stats
when due, backfill every uploads playlist (resumable), and fetch details plus
a first snapshot for every video that has none yet. Phase 2 adds daily new
uploads, the daily snapshot of all videos, drops and purges.

Usage:
    python scripts/fetch.py            # run (continues an unfinished backfill)
    python scripts/fetch.py --status   # print database counts, no API calls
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

def sync_channels(conn: sqlite3.Connection) -> int:
    """Upsert channels from the CSV. Identity columns only; stats go elsewhere."""
    with CSV_PATH.open(encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("channel_id")]
    for r in rows:
        uploads = r.get("uploads_playlist_id") or "UU" + r["channel_id"][2:]
        conn.execute("""
            INSERT INTO channels (channel_id, name, handle, niche, language, country,
                                  uploads_playlist_id, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(channel_id) DO UPDATE SET
                name=excluded.name, handle=excluded.handle, niche=excluded.niche,
                language=excluded.language, country=excluded.country,
                uploads_playlist_id=excluded.uploads_playlist_id, active=1
        """, (r["channel_id"], r["name"], r["handle"], r["niche"], r["language"],
              r["country"], uploads))
    conn.commit()
    return len(rows)


def refresh_channel_stats(conn: sqlite3.Connection, yt: YouTube, settings: dict) -> int:
    """channels.list for every active channel, if the last refresh is due (weekly)."""
    last = conn.execute("SELECT MAX(snap_date) FROM channel_snapshots").fetchone()[0]
    today = local_date(settings)
    if last:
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
                        uploads_playlist_id=COALESCE(?, uploads_playlist_id)
                        WHERE channel_id=?""",
                     (yt_mod.best_thumbnail(sn.get("thumbnails")), uploads, it["id"]))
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
        "SELECT video_id FROM videos WHERE last_seen IS NULL ORDER BY channel_id, video_id")]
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
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    conn = db.connect()
    if args.status:
        status(conn)
        return 0

    settings = load_settings()
    yt = YouTube(yt_mod.load_api_key(), quota_stop_at=settings["quota_stop_at"])
    run_id = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (utc_now(),)).lastrowid
    conn.commit()
    stopped = False
    notes = ""
    try:
        apply_description_storage(conn, settings)
        log(f"Channels in CSV: {sync_channels(conn)}")
        refresh_channel_stats(conn, yt, settings)
        backfill_playlists(conn, yt)
        fetch_new_video_details(conn, yt, settings)
    except QuotaStop as e:
        stopped, notes = True, str(e)
        log(f"Stopped: {e}. The next run continues where this one left off.")
    finally:
        conn.execute("""UPDATE runs SET finished_at=?, quota_used=?, quota_stopped=?, notes=?
                        WHERE run_id=?""", (utc_now(), yt.units, int(stopped), notes, run_id))
        conn.commit()
        log(f"Quota used this run: {yt.units} units.")
    status(conn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
