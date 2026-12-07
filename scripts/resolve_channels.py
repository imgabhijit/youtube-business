"""One-time setup (roadmap Phase 0): resolve channel handles to channel IDs.

For every row in config/channels.csv that has a handle but no channel_id, call
channels.list?forHandle=@handle (1 quota unit each) and write back ONLY the
identifiers: channel_id and uploads_playlist_id. Statistics are never written to
the CSV, because the CSV is committed to git.

Rows that already have a channel_id are not looked up again, so re-running is
safe and costs nothing. Their uploads_playlist_id is derived locally (UC... -> UU...).

Usage:
    python scripts/resolve_channels.py            # resolve and write the CSV
    python scripts/resolve_channels.py --dry-run  # resolve and report, write nothing
    python scripts/resolve_channels.py --check    # no API calls: report what is missing

The API key is read from the YOUTUBE_API_KEY environment variable, or from .env.
Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "config" / "channels.csv"
ENV_PATH = ROOT / ".env"
API_URL = "https://www.googleapis.com/youtube/v3/channels"
CHANNEL_ID_RE = re.compile(r"^UC[0-9A-Za-z_-]{22}$")


def load_api_key() -> str:
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not key and ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("YOUTUBE_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key or key == "paste_your_key_here":
        sys.exit("YOUTUBE_API_KEY is not set. Put it in .env or the environment.")
    return key


def read_rows() -> tuple[list[str], list[dict[str, str]]]:
    with CSV_PATH.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    if "uploads_playlist_id" not in fields:
        fields.insert(fields.index("channel_id") + 1, "uploads_playlist_id")
        for row in rows:
            row["uploads_playlist_id"] = ""
    return fields, rows


def write_rows(fields: list[str], rows: list[dict[str, str]]) -> None:
    tmp = CSV_PATH.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(CSV_PATH)


def uploads_from_channel_id(channel_id: str) -> str:
    return "UU" + channel_id[2:] if channel_id.startswith("UC") else ""


def lookup_handle(handle: str, key: str) -> dict | None:
    params = {
        "part": "id,snippet,statistics,contentDetails",
        "forHandle": "@" + handle.lstrip("@"),
        "key": key,
    }
    url = API_URL + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            reason = json.loads(body)["error"]["errors"][0]["reason"]
        except (ValueError, KeyError, IndexError):
            reason = body[:200]
        raise ApiError(e.code, reason) from None
    items = data.get("items") or []
    return items[0] if items else None


class ApiError(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(f"HTTP {status}: {reason}")
        self.status = status
        self.reason = reason


def normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def names_match(csv_name: str, yt_title: str) -> bool:
    a, b = normalise(csv_name), normalise(yt_title)
    if not a or not b:
        return False
    # The CSV often adds context in brackets, e.g. "Jay Clouse (Creator Science)".
    a_short = normalise(csv_name.split("(")[0])
    return a in b or b in a or (a_short and (a_short in b or b in a_short))


def check(rows: list[dict[str, str]]) -> int:
    bad = [r for r in rows if not CHANNEL_ID_RE.match(r.get("channel_id", ""))]
    no_uploads = [r for r in rows if not r.get("uploads_playlist_id", "").startswith("UU")]
    print(f"Rows: {len(rows)}")
    print(f"With a valid UC... channel_id: {len(rows) - len(bad)}")
    print(f"With an uploads_playlist_id: {len(rows) - len(no_uploads)}")
    for r in bad:
        print(f"  missing channel_id: {r['name']} (@{r['handle']})")
    done = not bad and not no_uploads
    print("Phase 0 done: all rows have a channel ID." if done else "Phase 0 not done yet.")
    return 0 if done else 1


def main() -> int:
    # Channel titles can hold emoji; the Windows console's default code page can't print them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="do not write the CSV")
    parser.add_argument("--check", action="store_true", help="no API calls; report status")
    args = parser.parse_args()

    fields, rows = read_rows()
    if args.check:
        return check(rows)

    # Rows that already have an ID: derive the uploads playlist locally, no API call.
    for row in rows:
        if row["channel_id"] and not row["uploads_playlist_id"]:
            row["uploads_playlist_id"] = uploads_from_channel_id(row["channel_id"])

    todo = [r for r in rows if not r["channel_id"] and r["handle"].strip()]
    print(f"{len(rows)} rows, {len(rows) - len(todo)} already have an ID, {len(todo)} to resolve.")
    if not todo:
        if not args.dry_run:
            write_rows(fields, rows)
        return check(rows)

    key = load_api_key()
    units = 0
    not_found: list[dict[str, str]] = []
    mismatched: list[tuple[dict[str, str], str]] = []
    try:
        for i, row in enumerate(todo, 1):
            handle = row["handle"].strip().lstrip("@")
            try:
                item = lookup_handle(handle, key)
            except ApiError as e:
                if e.reason in ("quotaExceeded", "dailyLimitExceeded"):
                    print(f"Quota exhausted after {units} units. Re-run tomorrow to continue.")
                    break
                if e.status in (400, 403):
                    print(f"API refused the request ({e}). Check the key and that "
                          "YouTube Data API v3 is enabled for its project.")
                    break
                print(f"  [{i}/{len(todo)}] @{handle}: error {e}, skipped")
                continue
            finally:
                units += 1
            if item is None:
                not_found.append(row)
                print(f"  [{i}/{len(todo)}] @{handle}: NOT FOUND")
                continue
            cid = item["id"]
            uploads = (item.get("contentDetails", {})
                           .get("relatedPlaylists", {})
                           .get("uploads")) or uploads_from_channel_id(cid)
            title = item.get("snippet", {}).get("title", "")
            row["channel_id"] = cid
            row["uploads_playlist_id"] = uploads
            flag = ""
            if not names_match(row["name"], title):
                mismatched.append((row, title))
                flag = "  <-- name differs, check"
            print(f"  [{i}/{len(todo)}] @{handle} -> {cid} ({title}){flag}")
    finally:
        if args.dry_run:
            print("Dry run: config/channels.csv not changed.")
        else:
            write_rows(fields, rows)
            print("Wrote config/channels.csv (identifiers only).")

    print(f"\nQuota used: {units} units.")
    if not_found:
        print(f"\nHandles that returned no channel ({len(not_found)}). Fix the handle or "
              "paste the channel ID into the CSV, then re-run:")
        for r in not_found:
            print(f"  {r['name']}: @{r['handle']}  {r['url']}")
    if mismatched:
        print(f"\nResolved, but the YouTube title differs from the name column "
              f"({len(mismatched)}). Check these by hand:")
        for r, title in mismatched:
            print(f"  {r['name']!r} vs YouTube {title!r}  (@{r['handle']}, {r['channel_id']})")
    print()
    return check(rows) if not args.dry_run else 0


if __name__ == "__main__":
    sys.exit(main())
