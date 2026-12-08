"""SQLite schema and connection for the radar database (roadmap section 5).

The database lives at data/radar.sqlite (git-ignored). In GitHub Actions it is
restored from and saved to the Actions cache. Set RADAR_DB to use another file.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "radar.sqlite"

SCHEMA_VERSION = 3


def pack_text(text: str | None) -> bytes | None:
    """Compress text for storage (videos.description is a zlib BLOB, about 1/3 the size)."""
    return zlib.compress(text.encode("utf-8"), 9) if text else None


def unpack_text(blob: bytes | str | None) -> str | None:
    """Read a stored description. Accepts old uncompressed text too."""
    if blob is None or isinstance(blob, str):
        return blob
    return zlib.decompress(blob).decode("utf-8")

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    channel_id          TEXT PRIMARY KEY,
    name                TEXT,
    handle              TEXT,
    niche               TEXT,
    language            TEXT,
    country             TEXT,
    uploads_playlist_id TEXT,
    thumbnail_url       TEXT,
    active              INTEGER NOT NULL DEFAULT 1,
    description         TEXT,                -- the channel's About text ('' if empty)
    published_at        TEXT                 -- when the channel was created (ISO 8601 UTC)
);

CREATE TABLE IF NOT EXISTS channel_snapshots (
    channel_id  TEXT NOT NULL REFERENCES channels(channel_id) ON DELETE CASCADE,
    snap_date   TEXT NOT NULL,              -- YYYY-MM-DD, IST
    subscribers INTEGER,
    video_count INTEGER,
    view_count  INTEGER,
    PRIMARY KEY (channel_id, snap_date)
);

CREATE TABLE IF NOT EXISTS videos (
    video_id           TEXT PRIMARY KEY,
    channel_id         TEXT NOT NULL REFERENCES channels(channel_id) ON DELETE CASCADE,
    title              TEXT,
    published_at       TEXT,                -- ISO 8601 UTC
    duration_s         INTEGER,
    format             TEXT,                -- long | short
    live_state         TEXT,                -- none | live | upcoming | ended
    thumbnail_url      TEXT,
    status             TEXT NOT NULL DEFAULT 'active',  -- active | gone
    missing_days       INTEGER NOT NULL DEFAULT 0,
    last_seen          TEXT,                -- NULL until details are fetched
    description        BLOB,                -- zlib-compressed; read with unpack_text()
    description_hash   TEXT,
    has_paid_promotion INTEGER,
    first_link         TEXT,
    first_link_domain  TEXT
);
CREATE INDEX IF NOT EXISTS idx_videos_channel_published ON videos(channel_id, published_at);
CREATE INDEX IF NOT EXISTS idx_videos_last_seen ON videos(last_seen);

CREATE TABLE IF NOT EXISTS video_snapshots (
    video_id  TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    snap_time TEXT NOT NULL,                -- ISO 8601 UTC
    views     INTEGER,
    likes     INTEGER,
    comments  INTEGER,
    PRIMARY KEY (video_id, snap_time)       -- also the (video_id, snap_time) index
);

CREATE TABLE IF NOT EXISTS video_scores (
    video_id   TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    score_date TEXT NOT NULL,
    outlier    REAL,
    basis      TEXT,
    g1         INTEGER,
    g7         INTEGER,
    vph        REAL,
    PRIMARY KEY (video_id, score_date)
);

CREATE TABLE IF NOT EXISTS video_tags (
    video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    tag_date TEXT NOT NULL,
    tag      TEXT NOT NULL,
    ratio    REAL,
    gain     INTEGER,
    basis    TEXT,
    PRIMARY KEY (video_id, tag_date, tag)
);

-- Resumable backfill: one row per channel, the next uploads-playlist page to read.
CREATE TABLE IF NOT EXISTS backfill_state (
    channel_id   TEXT PRIMARY KEY REFERENCES channels(channel_id) ON DELETE CASCADE,
    page_token   TEXT,
    pages_read   INTEGER NOT NULL DEFAULT 0,
    done         INTEGER NOT NULL DEFAULT 0,
    updated_at   TEXT
);

-- One row per run: the quota log.
CREATE TABLE IF NOT EXISTS runs (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    quota_used    INTEGER,
    quota_stopped INTEGER NOT NULL DEFAULT 0,
    notes         TEXT
);
"""


def db_path() -> Path:
    return Path(os.environ.get("RADAR_DB", DEFAULT_DB))


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path) if path else db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        conn.executescript(SCHEMA)
    else:
        if version < 2:
            # v2: descriptions stored compressed. Convert existing plain-text rows.
            rows = conn.execute("SELECT video_id, description FROM videos "
                                "WHERE typeof(description) = 'text'").fetchall()
            conn.executemany("UPDATE videos SET description=? WHERE video_id=?",
                             [(pack_text(d), v) for v, d in rows])
            conn.commit()
            if rows:
                print(f"Migrated {len(rows)} descriptions to compressed storage.", flush=True)
        if version < 3:
            # v3: the channel's About text and creation date (Channelytics).
            have = {r[1] for r in conn.execute("PRAGMA table_info(channels)")}
            for col in ("description", "published_at"):
                if col not in have:
                    conn.execute(f"ALTER TABLE channels ADD COLUMN {col} TEXT")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def vacuum(conn: sqlite3.Connection) -> None:
    """Rewrite the file so space freed by compression or deletes is given back."""
    conn.execute("VACUUM")


if __name__ == "__main__":
    # python scripts/db.py vacuum   -> shrink the database file
    if sys.argv[1:] == ["vacuum"]:
        path = db_path()
        before = path.stat().st_size
        c = connect()
        vacuum(c)
        c.close()
        print(f"{path}: {before / 1e6:.0f} MB -> {path.stat().st_size / 1e6:.0f} MB")
    else:
        sys.exit("usage: python scripts/db.py vacuum")
