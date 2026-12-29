"""Step J: score every video and tag trending / rising / evergreen / strong
evergreen (roadmap sections 7, 7.6 and 7.7), plus movers numbers over 6 windows.

Outlier score (section 7.7), every video, long and Shorts apart:
  normal   = median views of the 10 uploads before it on its channel, same format
             (needs 5; fewer -> no score)
  shape    = videos under 28 days only: the typical views / normal at that age,
             learned each day from every channel's recent videos and stored in the
             `shape` table (1 at 28+ days)
  expected = normal x shape
  outlier  = views / expected

Tags:
  trending  0-7 days    outlier >= 2, 1,000+ views, and not known to have gained 0 in 24 h
  rising    8-90 days   outlier >= 2 and still gaining (10%+ of its views in 7 days)
  evergreen 91+ days    7-day gain >= 3x the channel's recent uploads' 7-day gain,
                        and beat them on 4 of the last 7 days
  strong    evergreen, and beat recent uploads on 20 of the last 28 days

Movers: views gained over 24 h, 48 h, 72 h, 7, 14 and 28 days, each also as
"x recent uploads" (the median gain over the same window of the channel's 8-90-day
uploads, same format). All thresholds come from config/settings.yaml. Rerunning on
the same day replaces that day's scores, tags and shape.

Usage:
    python scripts/classify.py
"""

from __future__ import annotations

import math
import sqlite3
import sys
from array import array
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

import db
from fetch import load_settings, log

HOUR = 3600.0

# Gain windows, in days -> (min, max) hours between the two snapshots. Daily runs
# drift, so the snapshot closest to the target inside the window is used and the
# gain is scaled to exactly that many hours.
WINDOWS = {1: (18.0, 36.0), 2: (40.0, 60.0), 3: (60.0, 90.0), 7: (144.0, 192.0),
           14: (288.0, 384.0), 28: (600.0, 700.0)}
WIN_24H = WINDOWS[1]
WIN_7D = WINDOWS[7]
# Videos published within this many days keep their full series (shape history).
HISTORY_DAYS = 40
# A video needs a snapshot this recent to be classified today.
FRESH_HOURS = 36.0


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
    gains: dict | None = None          # window days -> views gained (scaled), None = unknown
    series: list[tuple[datetime, int]] | None = None  # recent videos only
    daily: array | None = None         # views gained on day k (0 = today), NaN = unknown

    @property
    def g1(self):
        return self.gains.get(1) if self.gains else None

    @property
    def g7(self):
        return self.gains.get(7) if self.gains else None

    # Cached: age is read millions of times when building peer lists. Set once `t` is known.
    @cached_property
    def age_h(self) -> float:
        return (self.t - self.published).total_seconds() / HOUR

    @cached_property
    def age_days(self) -> int:
        return int(self.age_h // 24)


@dataclass
class Result:
    outlier: float | None = None
    basis: str | None = None           # "prev10" when scored
    normal: float | None = None
    n_prev: int | None = None
    shape: float | None = None
    expected: float | None = None
    vph: float | None = None
    tags: list[tuple[str, float, int]] = field(default_factory=list)  # (tag, ratio, gain)
    m1: float | None = None            # views gained in the last 24 h (videos 24 h+ old)
    share: float | None = None         # m1 / all the channel's videos' m1
    x: dict = field(default_factory=dict)  # window -> gain / recent uploads' median gain
    mbasis: str | None = None          # yardstick of x: recent, wide, old_catalogue
    days: tuple | None = None          # (beat 7, known 7, beat 28, known 28), old videos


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


def age_band(age_h: float) -> int:
    """Shape age band: 0: 0-6 h, 1: 6-12 h, 2: 12-24 h, then 3 = day 2 ... 29 = day 28."""
    if age_h < 6:
        return 0
    if age_h < 12:
        return 1
    if age_h < 24:
        return 2
    return 2 + int(age_h // 24)


# -- loading ----------------------------------------------------------------

def load(conn: sqlite3.Connection, now: datetime, tz: ZoneInfo | None = None, n_days: int = 28):
    videos: dict[str, Video] = {}
    for r in conn.execute("""SELECT v.video_id, v.channel_id, v.published_at, v.format, v.live_state
                             FROM videos v JOIN channels c USING (channel_id)
                             WHERE c.active=1 AND v.status='active'
                               AND v.published_at IS NOT NULL AND v.format IS NOT NULL"""):
        videos[r[0]] = Video(r[0], r[1], parse_ts(r[2]), r[3], r[4] or "none")

    history_from = now - timedelta(days=HISTORY_DAYS)
    tz = tz or ZoneInfo("UTC")
    today = now.astimezone(tz).date()
    cur_id, series = None, []

    def finish(vid, s):
        v = videos.get(vid)
        if v is None or not s:
            return
        v.t, v.views = s[-1]
        last = len(s) - 1
        v.gains = {d: gain(s, last, 24 * d, w) for d, w in WINDOWS.items()}
        if v.published >= history_from:
            v.series = s
        # Daily gains, by the (local) date of the snapshot that ends the day.
        d = array("d", [math.nan]) * n_days
        for i in range(1, len(s)):
            k = (today - s[i][0].astimezone(tz).date()).days
            if 0 <= k < n_days:
                g = gain(s, i, 24, WIN_24H)
                if g is not None:
                    d[k] = g
        v.daily = d

    for vid, ts, views in conn.execute(
            "SELECT video_id, snap_time, views FROM video_snapshots "
            "WHERE views IS NOT NULL ORDER BY video_id, snap_time"):
        if vid != cur_id:
            finish(cur_id, series)
            cur_id, series = vid, []
        series.append((parse_ts(ts), views))
    finish(cur_id, series)
    return videos


# -- outlier: normal and shape ---------------------------------------------------

def normals(by_cf: dict, sample: int, min_prev: int) -> dict[str, tuple[float, int]]:
    """video id -> (median latest views of the `sample` uploads before it, how many used).
    Same channel and format; videos with fewer than `min_prev` earlier uploads get none."""
    out = {}
    for lst in by_cf.values():                  # newest first
        for i, v in enumerate(lst):
            prev = [p.views for p in lst[i + 1:i + 1 + sample] if p.views is not None]
            if len(prev) >= min_prev:
                out[v.id] = (float(median(prev)), len(prev))
    return out


def learn_shape(videos, norm: dict, fmt: str, cfg: dict) -> tuple[dict, list]:
    """Age band -> shape for one format, and the rows stored in the `shape` table.

    For every video under `shape_max_days` with a normal, each snapshot gives
    views / normal at that age (one value per video and band: the latest).
    Per band: the median. The medians are fitted to a curve that never falls with
    age (weighted by videos); bands with too few videos borrow the nearest band that
    has enough; capped at 1.
    """
    max_band = age_band(cfg["shape_max_days"] * 24) - 1        # day 28 -> band 29
    per_band: dict[int, list[float]] = defaultdict(list)
    for v in videos:
        if v.format != fmt or not v.series or v.id not in norm:
            continue
        n = norm[v.id][0]
        if n <= 0:
            continue
        seen = {}
        for t, views in v.series:
            b = age_band((t - v.published).total_seconds() / HOUR)
            if b <= max_band:
                seen[b] = views / n
        for b, r in seen.items():
            per_band[b].append(r)
    raw = {b: (median(per_band[b]) if per_band[b] else None, len(per_band[b]))
           for b in range(max_band + 1)}
    good = [b for b in raw if raw[b][1] >= cfg["shape_min_videos"]]
    fitted = monotone([(raw[b][0], raw[b][1]) for b in good])
    fit = dict(zip(good, fitted))
    used, rows = {}, []
    for b in range(max_band + 1):
        if good:
            src = min(good, key=lambda g: (abs(g - b), g))
            used[b] = max(min(fit[src], 1.0), cfg["shape_floor"])
        rows.append((fmt, b, raw[b][0], used.get(b), raw[b][1]))
    return used, rows


def monotone(points: list[tuple[float, int]]) -> list[float]:
    """Weighted pool-adjacent-violators: the closest non-decreasing fit to (value, weight)."""
    blocks = []                                   # [mean, weight, count]
    for val, w in points:
        blocks.append([val, w, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            v2, w2, n2 = blocks.pop()
            v1, w1, n1 = blocks.pop()
            blocks.append([(v1 * w1 + v2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    return [v for v, _, n in blocks for _ in range(n)]


# -- classification -----------------------------------------------------------

def classify(conn: sqlite3.Connection, settings: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    oc, tr, ri, ev = settings["outlier"], settings["trending"], settings["rising"], settings["evergreen"]
    tz = ZoneInfo(settings["timezone"])
    today = now.astimezone(tz).date()
    n_days = ev["strong_window_days"]
    videos = load(conn, now, tz, n_days)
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

    # Outlier: normal per video, shape per format and age band.
    norm = normals(by_cf, oc["sample"], oc["min_prev"])
    shape, shape_rows = {}, []
    for fmt in ("long", "short"):
        shape[fmt], rows = learn_shape(videos.values(), norm, fmt, oc)
        shape_rows += rows
    max_age_h = oc["shape_max_days"] * 24

    # Daily yardstick (section 7.6): per channel, format and day, the median views gained
    # that day by the channel's recent uploads (8-90 days old that day, latest
    # `norm_sample`); fewer than `norm_min` -> 8-180 days; still fewer -> 3x the median of
    # its old videos (91+ days, needs `old_catalogue_min`); else unknown (NaN).
    pub_date = {v.id: v.published.astimezone(tz).date() for v in videos.values()}
    lo_d, hi_d, wide_d = ri["age_days"][0], ri["age_days"][1], ri["widen_to_days"]
    day_norm: dict[tuple[str, str], array] = {}
    for key, lst in by_cf.items():
        norms = array("d", [math.nan]) * n_days
        for k in range(n_days):
            day = today - timedelta(days=k)
            recent, wide, old = [], [], []
            for p in lst:                                      # newest first
                g = p.daily[k] if p.daily is not None else math.nan
                if math.isnan(g):
                    continue
                a = (day - pub_date[p.id]).days
                if lo_d <= a <= hi_d and len(recent) < ev["norm_sample"]:
                    recent.append(g)
                if lo_d <= a <= wide_d and len(wide) < ev["norm_sample"]:
                    wide.append(g)
                if a >= ev["min_age_days"]:
                    old.append(g)
            if len(recent) >= ev["norm_min"]:
                norms[k] = median(recent)
            elif len(wide) >= ev["norm_min"]:
                norms[k] = median(wide)
            elif len(old) >= ev["old_catalogue_min"]:
                norms[k] = ev["old_catalogue_multiplier"] * median(old)
        day_norm[key] = norms

    floor_day = oc["min_yardstick_per_day"]          # yardsticks never below this many views a day

    def day_counts(v: Video) -> tuple[int, int, int, int]:
        """Days the video beat the yardstick, and days both were known: last 7, last 28."""
        norms = day_norm.get((v.channel, v.format))
        beat7 = known7 = beat = known = 0
        for k in range(n_days):
            g, n = v.daily[k], norms[k]
            if math.isnan(g) or math.isnan(n):
                continue
            won = g >= max(n, floor_day)
            known += 1
            beat += won
            if k < ev["daily_window"]:
                known7 += 1
                beat7 += won
        return beat7, known7, beat, known

    # Window yardsticks: per channel and format, the gains over each window of its
    # recent uploads (8-90 days; 8-180 if too few), newest first, and of its old videos.
    peers: dict[tuple[str, str], dict] = {}
    keep = ri["norm_sample"] + 1                          # +1: a video skips itself

    def peer_gains(key):
        if key not in peers:
            grp = {d: {"recent": [], "wide": [], "old": []} for d in WINDOWS}
            for p in by_cf[key]:
                if p.gains is None:
                    continue
                for d in WINDOWS:
                    g = p.gains[d]
                    if g is None:
                        continue
                    if in_age(p, lo_d, hi_d) and len(grp[d]["recent"]) < keep:
                        grp[d]["recent"].append((p.id, g))
                    if in_age(p, lo_d, wide_d) and len(grp[d]["wide"]) < keep:
                        grp[d]["wide"].append((p.id, g))
                    if p.age_days >= ev["min_age_days"]:
                        grp[d]["old"].append((p.id, g))
            peers[key] = grp
        return peers[key]

    def yardstick(v: Video, d: int) -> tuple[float, str] | None:
        g = peer_gains((v.channel, v.format))[d]
        for name in ("recent", "wide"):
            vals = [x for pid, x in g[name] if pid != v.id][:ri["norm_sample"]]
            if len(vals) >= ri["norm_min"]:
                return median(vals), name
        old = [x for pid, x in g["old"] if pid != v.id]
        if len(old) >= ev["old_catalogue_min"]:
            return ev["old_catalogue_multiplier"] * median(old), "old_catalogue"
        return None

    # 24 h share: its 24 h views / everything the channel gained today (day-1 videos'
    # views since upload included, so the total is the channel's whole day).
    day_total: dict[str, float] = defaultdict(float)
    for v in fresh:
        g = v.g1 if v.age_h >= 24 else float(v.views or 0)
        if g is not None:
            day_total[v.channel] += max(g, 0.0)

    results: dict[str, Result] = {}
    for v in fresh:
        res = Result(vph=(v.views / max(v.age_h, 1.0)) if v.age_h < 24
                     else (v.g1 / 24 if v.g1 is not None else None))

        # Outlier, every age.
        if v.id in norm and v.views is not None:
            res.normal, res.n_prev = norm[v.id]
            sh = 1.0
            if v.age_h < max_age_h:
                sh = shape[v.format].get(age_band(v.age_h))
            if sh is not None:
                res.shape = sh
                res.expected = max(res.normal * sh, oc["min_expected"])
                res.outlier = v.views / res.expected
                res.basis = "prev10"

        # Movers: gains over each window vs the channel's recent uploads.
        if v.age_h >= 24:
            res.m1 = v.g1
        for d in WINDOWS:
            g = v.gains[d]
            if g is None or v.age_h < 24 * d:
                continue
            ys = yardstick(v, d)
            if ys is not None:
                res.x[d] = g / max(ys[0], floor_day * d)
                if d == 7 or res.mbasis is None:
                    res.mbasis = ys[1]
        if res.m1 is not None:
            tot = day_total[v.channel]
            res.share = max(res.m1, 0.0) / tot if tot > 0 else None

        # Tags.
        o = res.outlier
        if v.age_days <= tr["max_age_days"]:
            stuck = tr.get("skip_zero_gain") and v.g1 is not None and int(v.g1) == 0
            if o is not None and o >= tr["ratio_min"] and v.views >= tr["min_views"] and not stuck:
                res.tags.append(("trending", o, int(v.views)))
        elif in_age(v, ri["age_days"][0], ri["age_days"][1]):
            g7 = v.g7
            if (o is not None and o >= ri["ratio_min"] and g7 is not None
                    and g7 >= ri["min_gain_7d"] and v.views
                    and g7 / v.views >= ri["min_recent_share"]):
                res.tags.append(("rising", o, int(g7)))
        elif v.age_days >= ev["min_age_days"]:
            res.days = day_counts(v)
            x7 = res.x.get(7)
            if (x7 is not None and x7 >= ev["ratio_min"] and v.g7 >= ev["min_gain_7d"]
                    and res.days[0] >= ev["daily_beat_min"]):
                res.tags.append(("evergreen", x7, int(v.g7)))
                if res.days[3] >= ev["strong_known_min"] and res.days[2] >= ev["strong_beat_min"]:
                    res.tags.append(("strong_evergreen", x7, int(v.g7)))
        results[v.id] = res

    # Write today's rows (replacing any from an earlier run today).
    d = today.isoformat()
    conn.execute("DELETE FROM video_scores WHERE score_date=?", (d,))
    conn.execute("DELETE FROM video_tags WHERE tag_date=?", (d,))
    conn.execute("DELETE FROM shape WHERE computed_on=?", (d,))
    as_int = lambda x: None if x is None else int(x)
    conn.executemany("""INSERT INTO video_scores (video_id, score_date, outlier, basis, g1, g7, vph,
                            m1, share, xr, d7, k7, d28, k28, normal, n_prev, shape, expected,
                            g2, g3, g14, g28, x7, x14, x2, x3, x28, mbasis)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     [(vid, d, r.outlier, r.basis, as_int(videos[vid].g1), as_int(videos[vid].g7), r.vph,
                       as_int(r.m1), r.share, r.x.get(1), *(r.days or (None, None, None, None)),
                       r.normal, r.n_prev, r.shape, r.expected,
                       *(as_int(videos[vid].gains[k]) for k in (2, 3, 14, 28)),
                       r.x.get(7), r.x.get(14), r.x.get(2), r.x.get(3), r.x.get(28), r.mbasis)
                      for vid, r in results.items()])
    conn.executemany("""INSERT INTO video_tags (video_id, tag_date, tag, ratio, gain, basis)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     [(vid, d, tag, ratio, g, r.mbasis if tag.endswith("evergreen") else r.basis)
                      for vid, r in results.items() for tag, ratio, g in r.tags])
    conn.executemany("""INSERT INTO shape (computed_on, format, age_band, median_ratio, used_ratio, videos_used)
                        VALUES (?, ?, ?, ?, ?, ?)""", [(d, *row) for row in shape_rows])
    conn.commit()

    summary = defaultdict(int)
    for vid, r in results.items():
        summary["scored"] += r.outlier is not None
        for tag, _, _ in r.tags:
            summary[f"{tag}:{videos[vid].format}"] += 1
    summary["fresh"] = len(fresh)
    summary["date"] = d
    summary["shape"] = {f: {b: round(x, 3) for b, x in shape[f].items()} for f in shape}
    return dict(summary)


def report(summary: dict) -> None:
    log(f"Classification for {summary.get('date')}: {summary.get('fresh', 0)} videos with a "
        f"fresh snapshot, {summary.get('scored', 0)} with an outlier score.")
    for tag in ("trending", "rising", "evergreen", "strong_evergreen"):
        log(f"  {tag:17} long {summary.get(tag + ':long', 0):6}   short {summary.get(tag + ':short', 0):6}")
    for fmt, sh in (summary.get("shape") or {}).items():
        if sh:
            pts = [0, 2, 3, 4, 6, 9, 16, 29]
            log(f"  shape {fmt:5} " + "  ".join(
                f"{['0-6h', '12-24h', 'd2', 'd3', 'd5', 'd8', 'd15', 'd28'][i]}={sh.get(b, 0):.2f}"
                for i, b in enumerate(pts)))
        else:
            log(f"  shape {fmt:5} not enough videos yet: under-28-day videos get no score")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    conn = db.connect()
    report(classify(conn, load_settings()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
