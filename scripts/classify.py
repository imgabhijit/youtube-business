"""Step J: classify videos as trending / rising / evergreen / strong evergreen
(roadmap section 7), and give every video an outlier score (section 7.5).

Every video is compared with its own channel's norm for the same format
(long or short). Fallbacks (section 7.4) apply when a channel lacks history,
and each result records its `basis`:
  channel_norm      the channel's own earlier videos at the same age
  channel_baseline  speed ÷ the channel's usual views (median of its recent
                    videos), compared with other videos of the same age and format
  subs_fallback     last resort: speed per 1,000 subscribers vs the niche
  old_catalogue     evergreen with no recent uploads

All thresholds come from config/settings.yaml. Rerunning on the same day
replaces that day's scores and tags.

Usage:
    python scripts/classify.py
"""

from __future__ import annotations

import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

import db
from fetch import load_settings, log

HOUR = 3600.0

# Windows for "24 h ago" and "7 days ago" snapshots, in hours. Daily runs drift,
# so the snapshot closest to the target inside the window is used and the gain
# is scaled to exactly 24 h or 168 h.
WIN_24H = (18.0, 36.0)
WIN_7D = (144.0, 192.0)
# Videos published within this many days keep their full series (trending history).
HISTORY_DAYS = 40
# A video needs a snapshot this recent to be classified today.
FRESH_HOURS = 36.0
# Floors for norms, so a channel whose norm is 0 does not divide by zero.
MIN_NORM_VIEWS = 1.0
MIN_NORM_PER_1K = 0.001


def parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass
class Video:
    id: str
    channel: str
    published: datetime
    format: str
    live: str
    t: datetime | None = None          # latest snapshot time
    views: int | None = None
    g1: float | None = None            # views gained, last 24 h (scaled)
    g7: float | None = None            # views gained, last 7 days (scaled)
    series: list[tuple[datetime, int]] | None = None  # recent videos only

    @property
    def age_h(self) -> float:
        return (self.t - self.published).total_seconds() / HOUR

    @property
    def age_days(self) -> int:
        return int(self.age_h // 24)


@dataclass
class Result:
    outlier: float | None = None
    basis: str | None = None
    vph: float | None = None
    tags: list[tuple[str, float, int]] = field(default_factory=list)  # (tag, ratio, gain)


# -- gains ------------------------------------------------------------------

def gain(series: list[tuple[datetime, int]], i: int, target_h: float,
         window: tuple[float, float]) -> float | None:
    """Views gained up to series[i] over ~target_h hours, scaled to exactly target_h."""
    t_end, v_end = series[i]
    best = None
    for j in range(i - 1, -1, -1):
        elapsed = (t_end - series[j][0]).total_seconds() / HOUR
        if elapsed > window[1]:
            break
        if elapsed >= window[0] and (best is None or
                                     abs(elapsed - target_h) < abs(best[0] - target_h)):
            best = (elapsed, series[j][1])
    if best is None:
        return None
    return (v_end - best[1]) * target_h / best[0]


def trending_bucket(age_days: float, buckets: list[list[float]]) -> int | None:
    """Index of the trending age bucket (day 1, days 2-3, days 4-7), or None."""
    for k, (lo, hi) in enumerate(buckets):
        last = k == len(buckets) - 1
        if lo <= age_days < hi or (last and lo <= age_days < hi + 1):
            return k
    return None


def trending_measure(series, i, published, buckets):
    """(bucket, views-per-hour measure, gain used for the floor) at series[i]."""
    t, views = series[i]
    age_h = (t - published).total_seconds() / HOUR
    b = trending_bucket(age_h / 24, buckets)
    if b is None:
        return None
    if b == 0:  # day 1: views since upload per hour
        return b, views / max(age_h, 1.0), views
    g = gain(series, i, 24, WIN_24H)
    if g is None:
        return None
    return b, g / 24, g


# -- loading ----------------------------------------------------------------

def load(conn: sqlite3.Connection, now: datetime):
    videos: dict[str, Video] = {}
    for r in conn.execute("""SELECT v.video_id, v.channel_id, v.published_at, v.format, v.live_state
                             FROM videos v JOIN channels c USING (channel_id)
                             WHERE c.active=1 AND v.status='active'
                               AND v.published_at IS NOT NULL AND v.format IS NOT NULL"""):
        videos[r[0]] = Video(r[0], r[1], parse_ts(r[2]), r[3], r[4] or "none")

    history_from = now - timedelta(days=HISTORY_DAYS)
    cur_id, series = None, []

    def finish(vid, s):
        v = videos.get(vid)
        if v is None or not s:
            return
        v.t, v.views = s[-1]
        v.g1 = gain(s, len(s) - 1, 24, WIN_24H)
        v.g7 = gain(s, len(s) - 1, 168, WIN_7D)
        if v.published >= history_from:
            v.series = s

    for vid, ts, views in conn.execute(
            "SELECT video_id, snap_time, views FROM video_snapshots "
            "WHERE views IS NOT NULL ORDER BY video_id, snap_time"):
        if vid != cur_id:
            finish(cur_id, series)
            cur_id, series = vid, []
        series.append((parse_ts(ts), views))
    finish(cur_id, series)

    channels = {}
    for cid, niche, subs in conn.execute("""
            SELECT c.channel_id, c.niche,
                   (SELECT subscribers FROM channel_snapshots s WHERE s.channel_id=c.channel_id
                    ORDER BY snap_date DESC LIMIT 1)
            FROM channels c WHERE c.active=1"""):
        channels[cid] = (niche, subs)
    return videos, channels


# -- classification -----------------------------------------------------------

def per_1k(value: float | None, subs: int | None) -> float | None:
    if value is None or not subs:
        return None
    return value / (subs / 1000)


def age_band(age_h: float, bucket: int) -> int:
    """Finer age groups for comparing videos fairly: 0-6 h, 6-12 h, 12-24 h, days 2-3, days 4-7."""
    if bucket == 0:
        return 0 if age_h < 6 else (1 if age_h < 12 else 2)
    return 2 + bucket


def rising_band(age_days: int) -> int:
    """Age groups for rising: 8-14 days, 15-30 days, 31+ days."""
    return 0 if age_days <= 14 else (1 if age_days <= 30 else 2)


def pool_median(pool: dict, niche: str, fmt: str, band: int, skip: str,
                min_niche: int, min_all: int) -> float | None:
    """Median of a pool's values, without the video itself: the niche's own if it has
    enough, else every niche of that format and age band."""
    vals = [x for vid, x in pool.get((niche, fmt, band), []) if vid != skip]
    if len(vals) < min_niche:
        vals = [x for (n, f, b), xs in pool.items() if f == fmt and b == band
                for vid, x in xs if vid != skip]
    return median(vals) if len(vals) >= min_all else None


def niche_median(values_by_key: dict, niche: str, fmt: str, extra, min_n: int) -> float | None:
    """Median of per-1,000-subscriber values in the niche; all niches if too few."""
    vals = values_by_key.get((niche, fmt, extra), [])
    if len(vals) < min_n:
        vals = [x for (n, f, e), xs in values_by_key.items() if f == fmt and e == extra for x in xs]
    return median(vals) if len(vals) >= min_n else None


def classify(conn: sqlite3.Connection, settings: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(settings["timezone"])).date()
    tr, ri, ev = settings["trending"], settings["rising"], settings["evergreen"]
    fb = settings["fallback"]
    fb_ratio = fb["ratio_min"]
    buckets = tr["age_buckets"]

    videos, channels = load(conn, now)
    fresh = [v for v in videos.values()
             if v.t is not None and (now - v.t).total_seconds() / HOUR <= FRESH_HOURS
             and v.live not in ("live", "upcoming")]

    # Group by channel and format, newest first.
    by_cf: dict[tuple[str, str], list[Video]] = defaultdict(list)
    for v in videos.values():
        if v.t is not None and v.live not in ("live", "upcoming"):
            by_cf[(v.channel, v.format)].append(v)
    for lst in by_cf.values():
        lst.sort(key=lambda v: v.published, reverse=True)

    def in_age(v: Video, lo: int, hi: int | None) -> bool:
        return v.age_days >= lo and (hi is None or v.age_days <= hi)

    # Channel baseline: median views of the channel's latest videos of the same format
    # that are old enough to have settled. Needs `baseline_min` of them.
    base: dict[tuple[str, str], float | None] = {}
    for key, lst in by_cf.items():
        vals = [p.views for p in lst if p.views is not None
                and p.age_days >= fb["baseline_min_age_days"]][:fb["baseline_sample"]]
        base[key] = max(median(vals), MIN_NORM_VIEWS) if len(vals) >= fb["baseline_min"] else None

    # Trending pool: speed ÷ baseline for every recent video, at every age it was
    # snapshotted (last ~4 weeks), one value per video and age band.
    tr_base_pool: dict[tuple, list[tuple[str, float]]] = defaultdict(list)
    for v in videos.values():
        bl = base.get((v.channel, v.format))
        if not v.series or bl is None or v.live in ("live", "upcoming"):
            continue
        seen = {}
        for i in range(len(v.series)):
            m = trending_measure(v.series, i, v.published, buckets)
            if m:
                age = (v.series[i][0] - v.published).total_seconds() / HOUR
                seen[age_band(age, m[0])] = m[1] / bl          # latest snapshot in the band wins
        niche = channels.get(v.channel, (None, None))[0]
        for band, x in seen.items():
            tr_base_pool[(niche, v.format, band)].append((v.id, x))

    # Current trending measures (for every new video) and niche pools for fallbacks.
    current_tr: dict[str, tuple] = {}
    tr_pool: dict[tuple, list[float]] = defaultdict(list)
    ri_pool: dict[tuple, list[float]] = defaultdict(list)
    ri_base_pool: dict[tuple, list[tuple[str, float]]] = defaultdict(list)
    for v in fresh:
        niche, subs = channels.get(v.channel, (None, None))
        if v.age_days <= tr["max_age_days"] and v.series:
            m = trending_measure(v.series, len(v.series) - 1, v.published, buckets)
            if m:
                current_tr[v.id] = m
                x = per_1k(m[1], subs)
                if x is not None:
                    tr_pool[(niche, v.format, m[0])].append(x)
        elif in_age(v, ri["age_days"][0], ri["age_days"][1]) and v.g7 is not None:
            x = per_1k(v.g7, subs)
            if x is not None:
                ri_pool[(niche, v.format, None)].append(x)
            bl = base.get((v.channel, v.format))
            if bl is not None:
                ri_base_pool[(niche, v.format, rising_band(v.age_days))].append((v.id, v.g7 / bl))

    results: dict[str, Result] = {}

    def evaluate(v: Video, res: Result) -> None:
        """Apply the age bucket's rule. Leaves res.outlier None when no norm exists yet."""
        niche, subs = channels.get(v.channel, (None, None))
        peers = by_cf[(v.channel, v.format)]

        if v.age_days <= tr["max_age_days"]:                       # NEW: trending
            if v.id not in current_tr:
                return
            b, m, floor_gain = current_tr[v.id]
            norms = []
            for p in peers:
                if p.published >= v.published or p.id == v.id or not p.series:
                    continue
                best = None
                for i in range(len(p.series)):
                    pm = trending_measure(p.series, i, p.published, buckets)
                    if pm and pm[0] == b:
                        age = (p.series[i][0] - p.published).total_seconds() / HOUR
                        if best is None or abs(age - v.age_h) < best[0]:
                            best = (abs(age - v.age_h), pm[1])
                if best:
                    norms.append(best[1])
                    if len(norms) == tr["norm_sample"]:
                        break
            bl = base.get((v.channel, v.format))
            pm = None if bl is None else pool_median(
                tr_base_pool, niche, v.format, age_band(v.age_h, b), v.id, fb["pool_min"], tr["norm_min"])
            if len(norms) >= tr["norm_min"]:
                ratio, basis, need = m / max(median(norms), MIN_NORM_VIEWS), "channel_norm", tr["ratio_min"]
            elif pm is not None:
                ratio, basis, need = (m / bl) / max(pm, 1e-9), "channel_baseline", fb_ratio
            else:
                nm = niche_median(tr_pool, niche, v.format, b, tr["norm_min"])
                x = per_1k(m, subs)
                if nm is None or x is None:
                    return
                ratio, basis, need = x / max(nm, MIN_NORM_PER_1K), "subs_fallback", fb_ratio
            res.outlier, res.basis = ratio, basis
            if ratio >= need and floor_gain >= tr["min_gain_24h"]:
                res.tags.append(("trending", ratio, int(floor_gain)))

        elif v.g7 is None:                                         # no 7-day data yet
            return

        elif in_age(v, ri["age_days"][0], ri["age_days"][1]):      # RECENT: rising
            others = [p.g7 for p in peers if p.id != v.id and p.g7 is not None
                      and in_age(p, ri["age_days"][0], ri["age_days"][1])][:ri["norm_sample"]]
            if len(others) < ri["norm_min"]:
                others = [p.g7 for p in peers if p.id != v.id and p.g7 is not None
                          and in_age(p, ri["age_days"][0], ri["widen_to_days"])][:ri["norm_sample"]]
            bl = base.get((v.channel, v.format))
            pm = None if bl is None else pool_median(
                ri_base_pool, niche, v.format, rising_band(v.age_days), v.id, fb["pool_min"], ri["norm_min"])
            if len(others) >= ri["norm_min"]:
                ratio, basis, need = v.g7 / max(median(others), MIN_NORM_VIEWS), "channel_norm", ri["ratio_min"]
            elif pm is not None:
                ratio, basis, need = (v.g7 / bl) / max(pm, 1e-9), "channel_baseline", fb_ratio
            else:
                nm = niche_median(ri_pool, niche, v.format, None, ri["norm_min"])
                x = per_1k(v.g7, subs)
                if nm is None or x is None:
                    return
                ratio, basis, need = x / max(nm, MIN_NORM_PER_1K), "subs_fallback", fb_ratio
            res.outlier, res.basis = ratio, basis
            if ratio >= need and v.g7 >= ri["min_gain_7d"]:
                res.tags.append(("rising", ratio, int(v.g7)))

        elif v.age_days >= ev["min_age_days"]:                     # OLD: evergreen
            recent = [p.g7 for p in peers if p.g7 is not None
                      and in_age(p, ri["age_days"][0], ri["age_days"][1])][:ev["norm_sample"]]
            if len(recent) >= ev["norm_min"]:
                norm, basis = median(recent), "channel_norm"
            else:
                old = [p.g7 for p in peers if p.id != v.id and p.g7 is not None
                       and p.age_days >= ev["min_age_days"]]
                if len(old) < ev["old_catalogue_min"]:
                    return
                norm, basis = ev["old_catalogue_multiplier"] * median(old), "old_catalogue"
            ratio = v.g7 / max(norm, MIN_NORM_VIEWS)
            res.outlier, res.basis = ratio, basis
            if ratio >= ev["ratio_min"] and v.g7 >= ev["min_gain_7d"]:
                res.tags.append(("evergreen", ratio, int(v.g7)))

    # Every fresh video gets a row (gains and VPH for the site); outlier stays
    # NULL when it cannot be judged yet, and the site shows "–".
    for v in fresh:
        res = Result(vph=(v.views / max(v.age_h, 1.0)) if v.age_h < 24
                     else (v.g1 / 24 if v.g1 is not None else None))
        evaluate(v, res)
        results[v.id] = res

    # Strong evergreen: evergreen at 3+ of the last 4 weekly checkpoints.
    window, required = ev["strong_weeks_window"], ev["strong_weeks_required"]
    for vid, res in results.items():
        ever = next((t for t in res.tags if t[0] == "evergreen"), None)
        if not ever:
            continue
        hits = 1
        for k in range(1, window):
            day = today - timedelta(days=7 * k)
            lo, hi = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
            if conn.execute("""SELECT 1 FROM video_tags WHERE video_id=? AND tag='evergreen'
                               AND tag_date BETWEEN ? AND ? LIMIT 1""", (vid, lo, hi)).fetchone():
                hits += 1
        if hits >= required:
            res.tags.append(("strong_evergreen", ever[1], ever[2]))

    # Write today's rows (replacing any from an earlier run today).
    d = today.isoformat()
    conn.execute("DELETE FROM video_scores WHERE score_date=?", (d,))
    conn.execute("DELETE FROM video_tags WHERE tag_date=?", (d,))
    conn.executemany("""INSERT INTO video_scores (video_id, score_date, outlier, basis, g1, g7, vph)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     [(vid, d, r.outlier, r.basis,
                       None if videos[vid].g1 is None else int(videos[vid].g1),
                       None if videos[vid].g7 is None else int(videos[vid].g7), r.vph)
                      for vid, r in results.items()])
    conn.executemany("""INSERT INTO video_tags (video_id, tag_date, tag, ratio, gain, basis)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     [(vid, d, tag, ratio, g, r.basis)
                      for vid, r in results.items() for tag, ratio, g in r.tags])
    conn.commit()

    summary = defaultdict(int)
    for vid, r in results.items():
        summary["scored"] += r.outlier is not None
        for tag, _, _ in r.tags:
            summary[f"{tag}:{videos[vid].format}:{r.basis}"] += 1
    summary["fresh"] = len(fresh)
    summary["date"] = d
    return dict(summary)


def report(summary: dict) -> None:
    log(f"Classification for {summary.get('date')}: {summary.get('fresh', 0)} videos with a "
        f"fresh snapshot, {summary.get('scored', 0)} scored.")
    totals = defaultdict(int)
    for k, n in summary.items():
        if k.count(":") == 2:
            totals[k.split(":")[0]] += n
    for tag in ("trending", "rising", "evergreen", "strong_evergreen"):
        log(f"  {tag}: {totals[tag]}")
        for k in sorted(k for k in summary if k.startswith(tag + ":")):
            _, fmt, basis = k.split(":")
            log(f"      {fmt:5} {basis:14} {summary[k]}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    conn = db.connect()
    report(classify(conn, load_settings()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
