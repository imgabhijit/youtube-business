"""YouTube Data API v3 client: batching, retries with backoff, and a quota counter.

Every request costs 1 unit for the endpoints used here (channels.list,
playlistItems.list, videos.list). The counter refuses new requests once it
reaches `quota_stop_at`, raising QuotaStop; the next run continues.
search.list (100 units) is never used.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Callable, Iterable, Iterator

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://www.googleapis.com/youtube/v3/"
BATCH = 50
RETRYABLE_REASONS = {"backendError", "internalError", "rateLimitExceeded",
                     "userRateLimitExceeded", "serviceUnavailable"}
QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded"}


class QuotaStop(Exception):
    """The run must stop making API calls: local guard reached or Google quota exhausted."""


class ApiError(Exception):
    def __init__(self, status: int, reason: str, message: str = ""):
        super().__init__(f"HTTP {status} {reason}: {message}".strip())
        self.status = status
        self.reason = reason


def load_api_key() -> str:
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("YOUTUBE_API_KEY="):
                key = line.split("=", 1)[1].strip().strip("\"'")
    if not key or key == "paste_your_key_here":
        raise SystemExit("YOUTUBE_API_KEY is not set (environment or .env).")
    return key


class YouTube:
    def __init__(self, api_key: str, quota_stop_at: int = 9000, workers: int = 8,
                 max_retries: int = 5, timeout: int = 30):
        self.key = api_key
        self.quota_stop_at = quota_stop_at
        self.workers = workers
        self.max_retries = max_retries
        self.timeout = timeout
        self.units = 0
        self._lock = threading.Lock()

    # -- low level ---------------------------------------------------------

    def _charge(self) -> None:
        with self._lock:
            if self.units >= self.quota_stop_at:
                raise QuotaStop(f"local quota guard reached ({self.units} units)")
            self.units += 1

    def get(self, endpoint: str, params: dict) -> dict:
        query = urllib.parse.urlencode({**params, "key": self.key})
        url = BASE + endpoint + "?" + query
        for attempt in range(self.max_retries + 1):
            self._charge()  # Google charges failed requests too.
            try:
                with urllib.request.urlopen(url, timeout=self.timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                status, reason, message = _parse_error(e)
                if reason in QUOTA_REASONS:
                    raise QuotaStop(f"YouTube quota exhausted ({reason})") from None
                retryable = status >= 500 or status == 429 or reason in RETRYABLE_REASONS
                if not retryable or attempt == self.max_retries:
                    raise ApiError(status, reason, message) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
                if attempt == self.max_retries:
                    raise
            time.sleep(min(60, 2 ** attempt) + random.random())
        raise AssertionError("unreachable")

    # -- endpoints ---------------------------------------------------------

    def channels(self, channel_ids: list[str]) -> list[dict]:
        """channels.list by ID, 50 per call."""
        items: list[dict] = []
        for chunk in chunks(channel_ids, BATCH):
            data = self.get("channels", {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(chunk), "maxResults": BATCH,
            })
            items.extend(data.get("items", []))
        return items

    def playlist_page(self, playlist_id: str, page_token: str | None = None
                      ) -> tuple[list[dict], str | None]:
        """One page (50 items) of a playlist. Missing playlist -> ([], None)."""
        params = {"part": "contentDetails", "playlistId": playlist_id, "maxResults": BATCH}
        if page_token:
            params["pageToken"] = page_token
        try:
            data = self.get("playlistItems", params)
        except ApiError as e:
            if e.status == 404 or e.reason == "playlistNotFound":
                return [], None
            raise
        return data.get("items", []), data.get("nextPageToken")

    def videos(self, video_ids: list[str]) -> list[dict]:
        """videos.list for up to 50 IDs (1 unit whatever the parts)."""
        assert len(video_ids) <= BATCH
        data = self.get("videos", {
            "part": "snippet,contentDetails,statistics,liveStreamingDetails,"
                    "paidProductPlacementDetails",
            "id": ",".join(video_ids), "maxResults": BATCH,
        })
        return data.get("items", [])

    # -- parallel helper ---------------------------------------------------

    def run_parallel(self, fn: Callable, jobs: Iterable) -> Iterator[tuple[object, object]]:
        """Run fn(job) on a thread pool and yield (job, result) as each finishes.

        Results are handled by the caller in the main thread, so database
        writes stay single-threaded. If a job raises QuotaStop, pending jobs are
        cancelled, finished results are still yielded, then QuotaStop is raised.
        """
        jobs = iter(jobs)
        stop: QuotaStop | None = None
        with ThreadPoolExecutor(self.workers) as pool:
            running: dict[Future, object] = {}

            def submit_next() -> None:
                # Fill the pool. `jobs` may be a live queue that grows while results
                # are handled, so it is polled again after every result.
                while stop is None and len(running) < self.workers * 2:
                    job = next(jobs, _END)
                    if job is _END:
                        return
                    running[pool.submit(fn, job)] = job

            submit_next()
            while running:
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for fut in done:
                    job = running.pop(fut)
                    try:
                        result = fut.result()
                    except QuotaStop as e:
                        stop = stop or e
                        continue
                    yield job, result
                    submit_next()
        if stop:
            raise stop


_END = object()


def _parse_error(e: urllib.error.HTTPError) -> tuple[int, str, str]:
    body = e.read().decode("utf-8", "replace")
    try:
        err = json.loads(body)["error"]
        first = (err.get("errors") or [{}])[0]
        return e.code, first.get("reason", ""), err.get("message", "")
    except (ValueError, KeyError, TypeError):
        return e.code, "", body[:200]


def chunks(seq: list, size: int) -> Iterator[list]:
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


# -- parsing ----------------------------------------------------------------

_DURATION_RE = re.compile(
    r"^P(?:(?P<w>\d+)W)?(?:(?P<d>\d+)D)?"
    r"(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$")
_URL_RE = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)
_TRAILING = ".,;:!?'\"*"


def parse_duration(value: str | None) -> int:
    """ISO 8601 duration (PT1H2M3S) -> seconds. Unknown or live -> 0."""
    m = _DURATION_RE.match(value or "")
    if not m:
        return 0
    p = {k: float(v) if v else 0 for k, v in m.groupdict().items()}
    return int(p["w"] * 604800 + p["d"] * 86400 + p["h"] * 3600 + p["m"] * 60 + p["s"])


def video_format(duration_s: int, short_max_seconds: int = 180) -> str:
    return "short" if 0 < duration_s <= short_max_seconds else "long"


def live_state(item: dict) -> str:
    content = item.get("snippet", {}).get("liveBroadcastContent", "none")
    if content in ("live", "upcoming"):
        return content
    return "ended" if item.get("liveStreamingDetails") else "none"


def best_thumbnail(thumbnails: dict | None) -> str | None:
    thumbnails = thumbnails or {}
    for size in ("medium", "high", "standard", "default"):
        if size in thumbnails:
            return thumbnails[size].get("url")
    return None


def first_link(description: str | None) -> tuple[str | None, str | None]:
    """First http(s) URL in a description and its host (lower-case, no www.)."""
    m = _URL_RE.search(description or "")
    if not m:
        return None, None
    url = m.group(0).rstrip(_TRAILING)
    host = urllib.parse.urlsplit(url).hostname or ""
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return url, host or None


def text_hash(text: str | None) -> str | None:
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None


def as_int(value) -> int | None:
    return int(value) if value not in (None, "") else None
