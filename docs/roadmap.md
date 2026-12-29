# YouTube Business: roadmap

A private research portal for one person (Abhi). It tracks 165 YouTube channels in the "grow a business with YouTube, content, AI and automation" niche, and answers two questions every day:

1. **What is trending in the niche right now?** New videos, across all channels, that are beating their own channel's normal pace.
2. **What is evergreen in the niche?** Old videos, across all channels, that are still pulling more views than the channel's new uploads, steadily, day after day.

Plus a daily view of **what moved today**: every video at least 24 hours old that gained 1,000+ views in the last 24 hours, with its outlier score against the channel's new uploads and its share of the channel's day (24 h movers, section 7.6).

Topics (which subjects keep winning) are worked out **manually, locally, with an LLM in Claude Code**, from the data this portal collects. Nothing about topics is computed automatically.

> This file is the build brief for Claude Code. Diagrams are Mermaid and render on GitHub and in VS Code.

---

## 1. Decisions already made

| Area | Decision |
|---|---|
| Channels | 165 (started as 130 from the Tracker sheet, cleaned up Dec 2026; Hindi channels moved to a separate list), exported as `config/channels.csv` (name, handle, channel_id, niche, language, country, url) |
| Languages | Hindi, English, Hinglish. No South Indian languages |
| Videos tracked | **Every video of every channel** (about 80,600 at start), long videos and Shorts |
| Run frequency | **Once a day**, about 06:00 IST, via cron-job.org → `workflow_dispatch` (same pattern as News Hub) |
| Channel stats | Refreshed **daily** (statistics, About text, join date: about 3 units) |
| Video stats | Snapshotted **daily** for every tracked video |
| Snapshot retention | **29 days**, under YouTube's 30-day limit for non-authorized statistics (29 so that a full 28-day window, day 0 to day 28, exists). This is the intended scope, not a compromise: all four signals (trending, rising, evergreen, strong evergreen) are equally core, and all of them fit inside 28 days. Lifetime history is not needed |
| Data in git | **Never.** SQLite lives in the Actions cache only (no database artifact: decided 2026-12-08, section 16); the site gets JSON through the Pages deploy |
| Shorts | Duration of 180 s or less = `short`. Always compared separately from long videos |
| Topics | Manual, local, LLM-driven (Claude Code). The portal only displays the result |
| Usage | Personal only, not a product |
| Per-video metrics | vidIQ-style: views and views per hour (VPH) for 24 h, first 7 days, first 28 days and all time, plus engagement and outlier (× channel norm). Charts limited to the 28-day window (section 9A) |
| Promoted videos | Tracked on their own page from iteration 1, using the API's paid-promotion flag plus the description link most likely to be the promotion. Full description and link analysis was brought forward to Phase 4c (section 17) |
| Money signals | Besides trending and evergreen, the portal shows how the niche makes money: sponsors, affiliate links, coupon codes, own products, booking links, emails and WhatsApp contacts (sections 17 and 18) |
| Look | Light and dark theme (auto follows the device; the Theme button in the header cycles Auto, Light, Dark and is remembered in the browser) |

---

## 2. Is the algorithm useful? (assessment)

**Yes, for this goal.** Comparing every video with its own channel's norm is how good outlier tools work. It removes the "big channels always win" problem and surfaces ideas that over-performed for the channel that made them, which is what's worth copying. Ranking those outliers across all 130 channels then gives a niche-wide view.

Known limits, built into the design:

| Limit | What we do |
|---|---|
| A ratio alone over-rewards tiny channels (50 → 200 views is "4×") | Minimum view floors on every tag (section 7) |
| Raw demand matters too, not only over-performance | Every list can be sorted by **raw gain** as well as by **× channel norm** |
| Paid promotion and external traffic inflate views, and the API can't tell | Accept it; the manual topic review is where this gets judged |
| One daily run misaligns with upload times | Day-1 videos use views per hour since upload |
| Channels that rarely post have little history | Fallback rules (section 7.4) |
| Live streams and premieres distort numbers | Excluded until finished, and tagged `live` |
| Old videos often spike because a new upload links to them | Still a valid evergreen signal; note it in the topic review |
| The strongest evergreen signal is **the same topic winning on several channels** | That's the manual topic step (section 10), fed by the evergreen list |

---

## 3. System overview

```mermaid
flowchart LR
    CRON[cron-job.org<br/>daily 06:00 IST] -->|workflow_dispatch| GHA[GitHub Actions<br/>daily.yml]
    SHEET[Tracker sheet] -->|export| CSV[config/channels.csv]
    CSV --> GHA
    CACHE[(Actions cache<br/>radar.sqlite)] <-->|restore / save| GHA
    GHA -->|YouTube Data API v3| YT[(YouTube)]
    GHA -->|build JSON + pages| PAGES[GitHub Pages site]
    PAGES -->|fetch site JSON over HTTPS| LOCAL[Local Claude Code<br/>topic session]
    LOCAL -->|topics.json, force-push| TOPICBR[topics branch<br/>single commit]
    LOCAL -->|gh workflow run| PUB[publish-topics.yml]
    TOPICBR --> PUB
    PUB -->|redeploy| PAGES
    GHA -->|run fails: quota or missing snapshots| MAIL[GitHub email]
```

---

## 4. Daily pipeline

```mermaid
flowchart TD
    A[Start daily run] --> B[Restore radar.sqlite from cache]
    B --> C{DB exists?}
    C -- No --> BF[Backfill: every video of every channel<br/>~3,400 units, once]
    C -- Yes --> D
    BF --> D[Refresh channel stats and About text<br/>channels.list, 3 units]
    D --> E[New uploads: playlistItems.list<br/>1 page per channel, 130 units]
    E --> F[Insert new video rows]
    F --> G[Snapshot all tracked videos<br/>videos.list x50, ~1,610 units]
    G --> H[Mark missing videos; drop if missing 2 days]
    H --> I[Purge snapshots older than 29 days]
    I --> J[Classify: trending / rising / evergreen]
    J --> K[Write site JSON: lists, links, Channelytics, run history]
    K --> L[Save radar.sqlite to cache]
    L --> M[Stamp asset versions, deploy Pages]
    M --> N[Health check: fail the run if quota ran out<br/>or over 2% of videos lack today's snapshot]
```

### 4.1 API calls and quota

| Step | Call | Parts | Batch | Units |
|---|---|---|---|---|
| Resolve handles → IDs (setup, once) | `channels.list?forHandle=@handle` | `id,snippet,statistics,contentDetails` | 1 handle per call | ~111 once (19 rows already have IDs) |
| Channel stats (daily) | `channels.list?id=` | `snippet,statistics,contentDetails` | 50 IDs | 3 |
| New uploads (daily) | `playlistItems.list` on uploads playlist (`UU…`) | `contentDetails` | 50 items, 1 page | 130 |
| Backfill (once) | `playlistItems.list`, all pages | `contentDetails` | 50 | ~1,800 once |
| New video details | `videos.list` | `snippet,contentDetails,statistics,liveStreamingDetails,paidProductPlacementDetails` | 50 | 1–2 |
| Daily snapshot | `videos.list` | `statistics,snippet,paidProductPlacementDetails` | 50 | ~1,610 |
| **Daily total** | | | | **~1,750 of 10,000** |

- `videos.list` costs 1 unit per call **whatever parts are requested**, so adding `snippet` and `paidProductPlacementDetails` to the daily snapshot is free in quota. It keeps titles, descriptions and the promotion flag refreshed daily. The response is larger (about 80,600 descriptions a day), so store the description only when its hash changes.
- `snippet.description` from `videos.list` is the full description (up to 5,000 characters). `search.list` would truncate it; another reason not to use it.
- Never use `search.list` (100 units per call).
- Quota guard: stop new calls at 9,000 units used; log it; the next run continues.
- Growth: about +24 units a month as new videos are added.
- One Google Cloud project only.

---

## 5. Data model (SQLite)

```mermaid
erDiagram
    CHANNELS ||--o{ CHANNEL_SNAPSHOTS : has
    CHANNELS ||--o{ VIDEOS : uploads
    VIDEOS ||--o{ VIDEO_SNAPSHOTS : has
    VIDEOS ||--o{ VIDEO_TAGS : gets
    VIDEOS ||--o{ VIDEO_SCORES : gets
    CHANNELS {
        text channel_id PK
        text name
        text handle
        text niche
        text language
        text country
        text uploads_playlist_id
        text thumbnail_url
        int active
    }
    CHANNEL_SNAPSHOTS {
        text channel_id FK
        date snap_date
        int subscribers
        int video_count
        int view_count
    }
    VIDEOS {
        text video_id PK
        text channel_id FK
        text title
        datetime published_at
        int duration_s
        text format
        text live_state
        text thumbnail_url
        text status
        int missing_days
        datetime last_seen
        text description
        text description_hash
        int has_paid_promotion
        text first_link
        text first_link_domain
    }
    VIDEO_SNAPSHOTS {
        text video_id FK
        datetime snap_time
        int views
        int likes
        int comments
    }
    VIDEO_SCORES {
        text video_id FK
        date score_date
        real outlier
        text basis
        int g1
        int g7
        real vph
        int m1
        real share
        real xr
        int d7
        int k7
        int d28
        int k28
    }
    VIDEO_TAGS {
        text video_id FK
        date tag_date
        text tag
        real ratio
        int gain
        text basis
    }
```

Notes:
- `format`: `long` or `short` (≤ 180 s).
- `live_state`: `none`, `live`, `upcoming`, `ended`. `live` and `upcoming` are skipped in classification.
- `status`: `active` or `gone`.
- `has_paid_promotion`: from `paidProductPlacementDetails.hasPaidProductPlacement`. This is the creator's own "includes paid promotion" declaration. Creators who don't tick it are not flagged (iteration 2 catches some of those from the description).
- `description`: stored **zlib-compressed** (read it with `db.unpack_text()`), and rewritten only when `description_hash` changes. `description_storage` in `settings.yaml` chooses `all` (every video's full text, the default) or `promoted` (full text only for paid-promotion videos; every video still keeps `first_link` and `description_hash`).
- `first_link`: the first `http(s)://` URL in the description, as written (no redirects followed in iteration 1). `first_link_domain`: its host, lower-case, without `www.`.
- `VIDEO_SCORES` columns added in schema v4 (section 7.6): `m1` views gained in 24 h (videos 24 h+ old), `share` of the channel's day, `xr` outlier vs new uploads (`m1` ÷ median `m1` of the channel's 8–90-day uploads); for old videos `d7`/`k7` and `d28`/`k28`, days beating the channel's new uploads and days known, last 7 and 28.
- `VIDEO_SNAPSHOTS`, `VIDEO_SCORES` and `VIDEO_TAGS` are purged beyond 29 days. `CHANNEL_SNAPSHOTS` too.
- `CHANNELS.description` (About text) and `CHANNELS.published_at` (join date) were added in schema version 3; `db.migrate()` upgrades older databases in place.
- `RUNS` keeps one row per run (start, finish, quota used, stopped early, notes); the site shows the last 14.
- `VIDEOS` rows are refreshed (title, thumbnail) whenever metadata changes, so they're never stale.
- Size estimate: 80,600 videos × 28 days ≈ 2.3 M snapshot rows plus 2.3 M score rows ≈ 150 MB. Compress (`zstd`) before saving to cache if needed.

---

## 6. Video lifecycle

```mermaid
stateDiagram-v2
    [*] --> Tracked: found in uploads playlist
    Tracked --> Tracked: daily snapshot
    Tracked --> Missing: not returned by videos.list
    Missing --> Tracked: returned again
    Missing --> Dropped: missing 2 days in a row
    Tracked --> Dropped: channel removed from channels.csv
    Tracked --> Cold: under 50 views/week for 4 weeks (optional, phase 6)
    Cold --> Tracked: weekly gain over 50
    Dropped --> [*]: row + snapshots deleted
```

- A video is **never dropped for low views**. Old videos can come back, and that's what evergreen detection looks for.
- The cold tier is optional. Without it, daily cost is ~1,750 units. With it, roughly 600–900.

---

## 7. Classification (runs daily, step J)

### 7.1 Age buckets

| Bucket | Age | Tag it can get |
|---|---|---|
| New | 0–7 days | **Trending** |
| Recent | 8–90 days | **Rising** |
| Old | over 90 days | **Evergreen**, **Strong evergreen** |
| 24 h or older | – | Listed on **24 h movers** (no tag; section 7.6) |

### 7.2 Flow

```mermaid
flowchart TD
    S[Video with today's snapshot] --> X{live or upcoming?}
    X -- Yes --> SKIP[Skip today]
    X -- No --> AGE{Age bucket}
    AGE -- 0-7 days --> T1[Measure: views per hour<br/>day 1: views / hours since upload<br/>day 2-7: last 24h gain / 24]
    AGE -- 8-90 days --> R1[Measure: 7-day gain]
    AGE -- over 90 days --> E1[Measure: 7-day gain]
    T1 --> T2{Channel has 5+ previous videos<br/>at same age, same format?}
    T2 -- Yes --> T3[Norm = median of last 10]
    T2 -- No --> T4[Fallback: per 1,000 subs<br/>vs niche median]
    T3 --> T5{>= 2x norm AND<br/>>= 1,000 views in 24h?}
    T4 --> T5
    T5 -- Yes --> TR[TRENDING]
    R1 --> R2{Channel has 5+ other videos<br/>aged 8-90 days, same format?}
    R2 -- Yes --> R3[Norm = median 7-day gain<br/>latest 30 of them]
    R2 -- No --> R4[Widen to 8-180 days;<br/>else per 1,000 subs vs niche]
    R3 --> R5{>= 2x norm AND<br/>>= 1,000 views in 7 days?}
    R4 --> R5
    R5 -- Yes --> RI[RISING]
    E1 --> E2{Channel has 5+ recent videos<br/>aged 8-90 days, same format?}
    E2 -- Yes --> E3[Norm = median 7-day gain<br/>of those recent videos]
    E2 -- No --> E4[Norm = 3x median 7-day gain<br/>of channel's old videos]
    E3 --> E5{>= 1x norm AND<br/>>= 1,000 views in 7 days?}
    E4 --> E5
    E5 -- Yes --> E7{Beat new uploads<br/>day by day on 4+ of<br/>the last 7 days? 7.6}
    E7 -- Yes --> EV[EVERGREEN]
    E7 -- No, one spike --> N
    EV --> E6{Beat new uploads on 20+<br/>of the last 28 days,<br/>21+ days known?}
    E6 -- Yes --> SE[STRONG EVERGREEN]
    T5 -- No --> N[No tag today]
    R5 -- No --> N
    E5 -- No --> N
```

### 7.3 Rules in full

> **Replaced on 2026-12-24 by section 7.7** (outlier vs the 10 uploads before the video, age shape, no 1,000-view floors). Sections 7.2–7.5 are kept as the history of the first rules.

All values live in `config/settings.yaml` (section 11).

**Trending (0–7 days)**
- Measure:
  - Day 1 (0–24 h old): `views_now / hours_since_upload`.
  - Days 2–7: `(views_now − views_24h_ago) / 24`.
- Norm: the median of the same measure for the channel's **previous 10** videos of the **same format**, taken **when they were the same age bucket** (day 1, days 2–3, days 4–7). It comes from the 28-day snapshots and needs at least **5** videos.
- Tag when the measure is at least **2×** the norm **and** the video gained at least **1,000** views in the last 24 h (day 1: at least 1,000 views in total).

**Rising (8–90 days)**
- Measure: `g7 = views_now − views_7d_ago`.
- Norm: the median `g7` of the channel's **other** videos aged 8–90 days, same format, latest **30**, minimum **5**.
- Tag when `g7` is at least **2×** the norm and at least **1,000**.
- Why 2× and not "above norm": half of any channel's videos sit above its median, so "above" would tag half of them.

**Evergreen (over 90 days)**
- Measure: `g7`.
- Norm: the median `g7` of the same channel's **recent** videos (8–90 days, same format, latest 30, minimum 5). This answers "is this old video earning more this week than the channel's new uploads?"
- Tag when `g7` is at least **1×** that norm and at least **1,000**, **and** the video beat the channel's new uploads **day by day on at least 4 of the last 7 days** (section 7.6). The weekly total alone can be one spike day (a share or an embed); the daily check keeps only steady videos.
- Also record `g1` (last-24h gain) for display.

**Strong evergreen** (changed 2026-12-08)
- Evergreen today **and** beat the channel's new uploads on **20 or more of the last 28 days**, with at least **21** of those days known (a missed run is unknown, not a fail). Section 7.6.
- Before: evergreen at 3 of the last 4 weekly checkpoints. The daily count is harder to fool and starts as soon as 22 daily snapshots exist, instead of waiting for weekly tags to build up.

### 7.4 Fallbacks (not enough history)

> Replaced by section 7.7: no channel-baseline or subscriber fallbacks. Fewer than 5 earlier uploads means no score.

| Case | Fallback |
|---|---|
| Trending: fewer than 5 comparable videos (new channel, rare uploader, first weeks of the system) | **Channel baseline** (changed 2026-12-08): `measure ÷ the channel's usual views` (median views of its latest 30 videos of the same format that are 7+ days old; needs 5). Compared with the median of the same value for **other videos at the same age**: 0–6 h, 6–12 h, 12–24 h, days 2–3, days 4–7, taken from every snapshot of the last ~4 weeks. The niche's own videos if it has 20, else all niches. Tag at 2× |
| Rising: fewer than 5 videos aged 8–90 days | Widen the window to 8–180 days. If still under 5, the channel baseline: `g7 ÷ usual views`, compared with videos aged 8–14, 15–30 or 31–90 days |
| Last resort (no baseline, or fewer than 5 same-age videos to compare) | `measure / (subscribers / 1,000)` compared with the niche median of the same value. Rare after the first days |
| Evergreen: channel has no recent uploads (19 channels in the current list) | Norm = 3 × median `g7` of the channel's **old** videos (minimum 10). The old video must clearly beat its own back catalogue |
| Warm-up, first 7 days of the system | Only day-1 and 24 h measures exist. Trending uses the channel baseline. Rising and evergreen start on day 8 |
| Daily checks (section 7.6): fewer than 5 new uploads that day | Widen to 8–180 days; else 3 × median of the channel's old videos that day (minimum 10); else that day is unknown |
| Strong evergreen | Starts once 21 daily gains are known (about day 22) |

Every tag records its `basis` (`channel_norm`, `channel_baseline`, `subs_fallback`, `old_catalogue`) so the page can show how it was judged.

Why the baseline replaced subscribers as the main fallback (2026-12-08): on the first day, comparison groups held only 1 to 6 videos per niche, videos were compared at very different ages (2 h vs 23 h, and the first hours always look fastest), and subscriber counts undervalue big channels with many inactive subscribers. Two videos with almost the same views per 1,000 subscribers scored 32× and 3.5×.

### 7.5 Outlier score and niche-wide ranking (the point of the portal)

**Every tracked video gets an outlier score every day**, tagged or not. It's the ratio from its own age bucket:

| Bucket | Outlier score |
|---|---|
| New (0–7 days) | Views per hour ÷ the channel's same-age norm (trending norm) |
| Recent (8–90 days) | 7-day gain ÷ the channel's 8–90-day norm (rising norm) |
| Old (over 90 days) | 7-day gain ÷ the channel's recent-video norm (evergreen norm) |
| Fallback cases (section 7.4) | The fallback ratio, with `basis` showing which rule was used |
| Live, upcoming, or no gain data yet | No score (shown as "–", listed last) |

Stored in `VIDEO_TAGS` as `ratio` for tagged videos, and in a `VIDEO_SCORES` row (video_id, score_date, outlier, basis, g1, g7, vph, and the section 7.6 columns) for every video; both purged after 29 days.

**Every list page is sorted by outlier score, highest first.** Two alternative sorts are one click away:

1. **Outlier score** (default, descending): finds the outliers.
2. **Raw gain** (24 h or 7 d): finds the biggest absolute demand.
3. **Per 1,000 subscribers**: finds small-channel breakouts.

All videos come **from all 165 channels together**. Filters on every list: niche, language, country, format (long or short), channel, age range, basis, and a title search.

### 7.6 Daily checks and 24 h movers (added 2026-12-08)

Two gaps in the weekly rules: a 7-day total can be **one spike day**, and nothing asked "**which video, of any age, got the most views today?**". Both are answered from the snapshots we already take. **No extra API calls.**

**Building block: daily gains.** Every video has one snapshot a day. The gain for a day is the difference between that day's snapshot and the one before, scaled to exactly 24 h (the same `gain()` as everywhere else; the earlier snapshot must be 18–36 h before). If a run was missed, the gap is too long and that day is **unknown**, never guessed. With 29 days of snapshots kept, each video has up to **28 daily gains**, indexed by the IST date of the snapshot that ends the day.

```
snapshots   Dec 1   Dec 2   Dec 3   (missed)  Dec 5
views       50,000  51,600  53,300     –      56,700
daily gain     –    +1,600  +1,700  unknown   unknown (48 h gap)
```

**Yardstick: what the channel's new uploads got that day.** For channel C, format F (long or Short, never mixed) and day d:

```
recent_norm(C, F, d) = median gain on day d of C's videos of format F
                       that were 8–90 days old on day d (latest 30)
    fewer than 5 → widen to 8–180 days
    still fewer  → 3 × median gain that day of C's old videos (91+ days; needs 10)
    still fewer  → unknown
```

Same day against same day, so weekend dips and channel-wide swings cancel out.

```mermaid
flowchart LR
    S[29 daily snapshots<br/>per video] --> G[Daily gains<br/>up to 28 per video<br/>missed day = unknown]
    G --> N[Yardstick per channel,<br/>format and day:<br/>median of new uploads 8-90 d]
    G --> M[24 h movers<br/>today's gain, share of<br/>the channel's day,<br/>outlier vs new uploads]
    N --> M
    G --> D[Old videos: day by day,<br/>gain >= yardstick?]
    N --> D
    D --> E7[Evergreen needs<br/>4+ of last 7 days]
    D --> E28[Strong evergreen needs<br/>20+ of last 28 days]
```

**1. 24 h movers** (`movers.html`, videos at least 24 hours old; younger ones are on Trending only). Changed 2026-12-09 to the owner's formula:

```
m1        = views gained in the last 24 h (video at least 24 h old)
new_med   = median m1 of the channel's uploads aged 8–90 days, same format,
            not the video itself (needs 5; else no score)
outlier   = m1 ÷ new_med            e.g. new_med 100, video 200 → 2×
share     = m1 ÷ everything the channel gained today (day-1 videos' views since upload included)
listed if m1 ≥ 1,000
old beating new = 91+ days old AND outlier ≥ 1
```

No fallbacks here: if a channel has fewer than 5 uploads aged 8–90 days, the movers page shows no outlier for it (the evergreen daily check below keeps its fallbacks).

| Show filter | Keeps |
|---|---|
| All videos | every row, sorted by views in 24 h |
| Old beating new | 91+ days old **and** outlier ≥ 1: old videos out-earning the channel's new uploads today (early evergreen signal, same day) |
| Hide new uploads | older than 7 days (Trending already covers the newest) |

```
Channel X today: new uploads' median 1,500 a day; channel total 45,000
"How I budget…"  3 yrs  +18,400  41%  12.3×  ← old beating new
"Tax tips"       8 mo    +1,900   4%   1.3×   ← old beating new
"New upload"     2 d    +12,100  27%            (hidden by "Hide new uploads")
```

**2. Evergreen: daily consistency.** For an old video, each of the last 7 days is *beat* (gain ≥ yardstick), *miss*, or *unknown*. Evergreen needs the weekly rule **and 4 or more beats**. Fewer than 4 known days cannot pass: no tag on missing data.

```
new uploads ≈ 1,430 a day          Mon    Tue   Wed   Thu   Fri   Sat   Sun   week     beats
Video A (one spike)             10,000    300   300   300   300   300   300   11,800   1/7  ✗
Video B (steady)                 1,600  1,700 1,500 1,800 1,600 1,700 1,900   11,800   7/7  ✓
```

Both pass the weekly rule at 1.18×; only B is evergreen.

**3. Strong evergreen: days, not weekly tags.** Evergreen today, 20+ beats in the last 28 days, 21+ days known.

**4. Shown on the site.** "Days beating new" on Evergreen (`6/7`), Strong evergreen (`23/28`) and 24 h movers (the 7-day count for old videos).

Cost: about 130 channels × ~80,000 videos × 28 days of subtraction in the classify step, a few seconds; one extra JSON file (`movers.json`).

### 7.7 Outlier vs the 10 uploads before, with an age shape (2026-12-24)

Why: the first rules inflated scores (58× where vidIQ showed 3.25×, 794× on Rising,
21,082,569× for one Short whose niche median was 0) and the 1,000-view floors hid small
channels' hidden gems. vidIQ's breakout score and 1of10's score were decoded from real
pages: both divide a video's views by the median views of ~10 neighbouring uploads of
the same format. We use vidIQ's version ("10 before": stable, history never changes)
plus our own age adjustment for young videos.

**Steps, every video, every day, long and Shorts apart**

1. **Views**: the latest snapshot.
2. **Normal** = median views of the **10 uploads before it** on its channel, same format.
   Fewer than 5 earlier uploads: no score.
3. **Age shape** (videos under 28 days): for every video under 28 days and each of its
   snapshots, `views ÷ its normal` at that age. Per format and age band (0–6 h, 6–12 h,
   12–24 h, day 2 … day 28) the median, fitted to a curve that never falls with age,
   capped at 1. Bands with under 10 videos borrow the nearest band. Stored daily in
   table `shape (computed_on, format, age_band, median_ratio, used_ratio, videos_used)`.
   At 28+ days the shape is 1.
4. **Expected** = normal × shape (never below 10 views). **Outlier** = views ÷ expected.
5. **Momentum**: views gained over 24 h, 48 h, 72 h, 7, 14 and 28 days, each ÷ the median
   gain over the same window of the channel's uploads aged 8–90 days, same format
   (8–180 if under 5; else 3× its old videos' median, minimum 10). Stored as `x1`/`xr`,
   `x2`, `x3`, `x7`, `x14`, `x28` with `mbasis` (recent, wide, old_catalogue).

**Tags**

| Tab | Age | Rule |
|---|---|---|
| Trending | 0–7 days | outlier ≥ 2, 100+ views |
| Rising | 8–90 days | outlier ≥ 2 **and still gaining**: 10%+ of its views in the last 7 days, 50+ in 7 days |
| Evergreen | 91+ days | `x7` ≥ 3 (week vs new uploads), beat new uploads on 4 of the last 7 days, 100+ in 7 days |
| Strong evergreen | 91+ days | evergreen and 20 of the last 28 days (21+ known) |
| Movers | any | listed when it gained 100+ views a day over any window; the page picks the window |

Example: Skill Leap AI, "ChatGPT Makes Videos Now?", 6 days old, 181,658 views. Normal
19,834 (10 long videos before it). Shape at day 7 = 0.66. Expected 13,021. Outlier 13.9×.

**Stored per video per day** (`video_scores`): outlier, normal, n_prev, shape, expected,
g1, g2, g3, g7, g14, g28, xr (24 h), x2, x3, x7, x14, x28, mbasis, d7/k7/d28/k28, share.

**Site**: every list has a Long / Shorts switch (radio buttons, Long by default; the
choice carries across the menu), tag and minimum-views filters, and Download CSV with
every number above. The channel page's Videos and Promoted videos tabs and its "What
drove views" table have the same switch.

## 8. Warm-up timeline

| Day | What works |
|---|---|
| 1 | Backfill done. Channel list and all videos visible; no gains yet |
| 2 | 24 h gains and the day-1 views-per-hour measure. Trending through the channel baseline. 24 h movers starts (outlier vs new uploads from day 9, when 8–90-day uploads have 24 h gains) |
| 8 | 7-day gains. Rising and evergreen start (evergreen also needs 4 beaten days of the last 7) |
| ~15–28 | Channel norms for trending fill in as new uploads collect same-age history |
| ~22 | Strong evergreen starts (21 known daily gains) |

---

## 9A. Per-video metrics (vidIQ-style)

The goal is the vidIQ video panel: engagement, outlier, VPH, and views and VPH for 24 h, first 7 days, first 28 days and all time, with a VPH-over-time chart.

| Metric | Formula | Available when |
|---|---|---|
| Views (all time) | `views_now` from the API | Always |
| Views, last 24 h | `views_now − views_24h_ago` | From day 2 of tracking |
| VPH (current) | Day 1: `views_now / hours_since_upload`. After: `views_24h / 24` | Always (day 1) / from day 2 |
| Views, first 7 days | `views` at the snapshot nearest to age 7 days | Only while the video is **28 days old or less**, and only for videos uploaded after tracking started |
| VPH, first 7 days | `views_first_7d / 168` | Same as above |
| Views, first 28 days | `views` at the snapshot nearest to age 28 days | Only on the day the video turns 28 days old (then it ages out) |
| VPH, all time | `views_now / hours_since_upload` | Always |
| Engagement | `(likes + comments) / views × 100` | Always |
| Outlier | `measure / channel norm` (section 7) | Once the channel has a norm |
| VPH over time chart | One point per day: `views gained that day / 24` | Last **28 days** only (rolling) |

### How this differs from vidIQ, and why

- **No lifetime curves.** vidIQ shows VPH over a video's whole life (the screenshot covers 114 days). That needs statistics kept for months. vidIQ is an audited YouTube partner; under YouTube's derived-metrics policy, audited analytics developers can apply to keep statistics longer. This portal keeps 28 days, so the chart shows the **last 28 days** of any video, and "first 7 / first 28 days" exists only for videos still inside that window.
- **Daily resolution.** One run a day gives one point per day. vidIQ's sharp first-hours spike needs hourly data.
- **Optional early tracking (phase 6).** A small second workflow, every 3 hours, snapshotting only videos under 48 hours old (about 80 videos, 2 calls, about 16 units a day) would give the first-day curve. It breaks the "once a day" rule only for brand-new videos. Off by default.

### Video detail page

`video.html?id=<video_id>`: title, channel, thumbnail, publish date, the metric tiles above, tabs **24 h / First 7 days / First 28 days / All**, and the VPH-over-time chart (Chart.js, last 28 days). If the video has paid promotion, it also shows the flag and the first link.

---

## 9. Site pages

All pages are static HTML and JS reading JSON written by step K. Every page shows "Data as of <date, time IST>".

| # | Page | File | Data | Content | Default sort |
|---|---|---|---|---|---|
| 1 | Trending | `index.html` | `trending.json` | Videos tagged trending (0–7 days). Columns: thumbnail, title, channel, age, views now, 24 h gain, views per hour, outlier score, basis | Outlier score, descending |
| 2 | Rising | `rising.html` | `rising.json` | Videos tagged rising (8–90 days). Columns: age, views now, 7-day gain, 24 h gain, outlier score, basis | Outlier score, descending |
| 3 | Evergreen | `evergreen.html` | `evergreen.json` | Videos tagged evergreen this week (over 90 days old). Columns: age (months), views now, 7-day gain, 24 h gain, outlier score, days beating new uploads (of the last 7), basis | Outlier score, descending |
| 4 | Strong evergreen | `strong-evergreen.html` | `strong_evergreen.json` | Evergreen today and beating new uploads on 20+ of the last 28 days. Columns as Evergreen, with days beating new (of 28) and the 4 weekly outlier scores | Outlier score (this week), descending; ties by average of the 4 weekly scores |
| 12 | 24 h movers | `movers.html` | `movers.json` | Section 7.6. Videos 24 h+ old with 1,000+ views in 24 h: views in 24 h, outlier vs new uploads (24 h views ÷ median of the channel's 8–90-day uploads), share of the channel's day, days beating new (7, old videos), 7-day gain. Show filter: All, Old beating new, Hide new uploads | Views in 24 h, descending |
| 5 | Promoted | `promoted.html` | `promoted.json` | Every video with `has_paid_promotion = true`. Columns: thumbnail, title, channel, age, views, 24 h gain, VPH, outlier score, the description link most likely to be the promotion (section 17; first link if none is typed), its domain and type. Summary block by domain: which sponsors or products appear most, across how many channels | Outlier score, descending |
| 6 | All videos | `videos.html` | `all_videos.json` (compact rows) | Every tracked video (~80,600): title, channel, age, format, views, 24 h gain, 7-day gain, outlier score, current tag if any. Paginated at 100, with title search. Shows near-misses (for example 1.8× when trending needs 2×) | Outlier score, descending |
| 7 | Channels | `channels.html` | `channels.json` | All 165 channels: subscribers, 7-day change, views gained in 24 h and 7 d, video count, uploads in 30 days, last upload, sponsors in 90 days, last sponsor, counts of trending / rising / evergreen / strong evergreen / promoted videos, and the channel's own email under its name. Click → Channelytics. At the bottom, **Run history** (last 14 runs: when, how long, quota, result; tags per day); `channels.html#runs` opens it | Number of tagged videos, descending |
| 8 | Video detail | `video.html?id=` | `videos/<id>.json` (only for tagged and promoted videos) | Section 9A: metric tiles, 24 h / 7 days / 28 days / All tabs, 28-day VPH chart. Untagged videos show the row data from All videos | – |
| 11 | Channelytics | `channel.html?id=` | `channels/<id>.json` | Section 18: one channel at a glance: About, views gained, frequency, promotions, own links and contacts, videos | – |
| 9 | Topics | `topics.html` | `topics.json` | The latest **manual** topic session (section 10), with its run date. Empty until the first run | As the session sets it |
| 10 | Links | `links.html?tab=` | `links/<type>.json`, `links/<type>-<n>.json` | Section 17. Tabs: Sponsors, Affiliate, Coupons, Emails, Own products, Booking & leads, Short links, YouTube, Social, Other. Each tab lists sites (or profiles, or linked videos) with channels, videos, views, latest use, declared-paid count and markers; click one for every link behind it with the text around it, then Copy for an LLM, Download .txt or .csv. The video detail page lists every link in that video's description with its type | Channels, descending |

Every page shows "Data as of <date, time IST>" and the Theme button. Video titles link to YouTube. Thumbnails use the API's URLs (no downloads). `all_videos.json` is about 8 MB raw (around 2 MB compressed by Pages); load it once and filter in the browser.

---

## 10. Topics (manual, local, LLM): option A

Decision: topics are made **only in a local Claude Code session**. No LLM API runs in GitHub Actions. (An automated Gemini-in-a-workflow option was considered and deferred.)

Because API data is never in git, a local clone has no data. The session reads the **published site JSON** instead, which already holds everything clustering needs.

```mermaid
flowchart TD
    A[Start a Claude Code session<br/>in the local clone] --> B[scripts/fetch_site_data.py<br/>downloads from the Pages URL:<br/>trending, rising, evergreen,<br/>strong_evergreen, all_videos]
    B --> C[Writes local/topic_input.json<br/>git-ignored: title, channel, niche,<br/>language, format, age, gains,<br/>outlier score, tag]
    C --> D[Claude Code clusters titles into topics<br/>following docs/topic-session.md]
    D --> E[You review: merge, split,<br/>rename, drop clusters]
    E --> F[topics.json<br/>validated against schema]
    F --> G[scripts/push_topics.sh<br/>force-push to topics branch,<br/>single commit]
    G --> H[gh workflow run publish-topics.yml]
    H --> I[Topics page updated in ~2 min]
```

### Steps
1. **Fetch:** `python scripts/fetch_site_data.py` downloads the five JSON files from `https://imgabhijit.github.io/youtube-business/data/` into `local/` (git-ignored). If the site is behind Cloudflare Access, the script uses a service token from `.env`.
2. **Prepare:** the same script merges them into `local/topic_input.json`. Videos tagged in the last run carry their tag; the rest come from All videos (top 2,000 by outlier score, to give the LLM context on near-misses).
3. **Cluster:** Claude Code reads `docs/topic-session.md`, which holds the instructions, the output schema and the rules below, and proposes topic clusters.
4. **Review:** you edit the clusters in the session.
5. **Write:** `topics.json`, checked against `schemas/topics.schema.json`.
6. **Publish:** `scripts/push_topics.sh` commits `topics.json` alone on an orphan `topics` branch and force-pushes it (one commit, no history). Then it runs `gh workflow run publish-topics.yml`.
7. **Deploy:** `publish-topics.yml` restores the latest `radar.sqlite` from the Actions cache (read only, no API calls), reruns `build_site_data.py`, adds `topics.json` from the `topics` branch, and redeploys Pages. The daily run also picks up `topics.json` from the `topics` branch every day.

There is no database download (no artifact, section 16 item 2): the site JSON is the input. `videos/<id>.json` holds the 28-day history of every tagged and promoted video.

### What the clustering looks for
- Topics that are evergreen or strong evergreen on **2 or more channels**: the strongest signal.
- Topics trending or rising now with no evergreen version yet: timely ideas.
- The same topic winning in both Hindi and English.
- Within each topic, the best-performing title formats, as examples.

### `topics.json` shape
```json
{
  "generated_at": "2026-12-20T10:30:00+05:30",
  "source_data_as_of": "2026-12-20T06:05:00+05:30",
  "topics": [
    {
      "topic": "n8n automation for beginners",
      "summary": "Step-by-step n8n builds; strongest in English, rising in Hindi.",
      "signal": "strong_evergreen",
      "channels": 4,
      "videos": ["videoId1", "videoId2"],
      "counts": { "trending": 1, "rising": 2, "evergreen": 3, "strong_evergreen": 2 },
      "total_gain_7d": 84000,
      "languages": ["English", "Hindi"]
    }
  ]
}
```

### Rules
- `topics.json` holds labels, summaries, counts and video IDs. Its numbers are a snapshot; the page shows `source_data_as_of`.
- Regenerate it at least every 30 days, or clear it, so nothing outlives the limit. `publish-topics.yml` hides the Topics page content if `generated_at` is over 30 days old.
- `local/` and any downloaded database stay out of git (`.gitignore`). Delete them after the session.
- Sending titles to an LLM: check the current YouTube API Developer Policies for any limit on passing API data to AI services before the first run.

---

## 11. Config

`config/settings.yaml`:

```yaml
timezone: Asia/Kolkata
snapshot_retention_days: 29
channel_refresh_days: 1
short_max_seconds: 180
quota_stop_at: 9000
description_storage: all     # or 'promoted'

trending:
  max_age_days: 7
  ratio_min: 2.0
  min_gain_24h: 1000
  norm_sample: 10
  norm_min: 5
  age_buckets: [[0, 1], [1, 3], [3, 7]]

rising:
  age_days: [8, 90]
  ratio_min: 2.0
  min_gain_7d: 1000
  norm_sample: 30
  norm_min: 5
  widen_to_days: 180

evergreen:
  min_age_days: 91
  ratio_min: 1.0
  min_gain_7d: 1000
  norm_sample: 30
  norm_min: 5
  old_catalogue_multiplier: 3.0
  old_catalogue_min: 10
  daily_window: 7            # section 7.6: beat new uploads on ...
  daily_beat_min: 4          # ... 4+ of the last 7 days
  strong_window_days: 28
  strong_beat_min: 20        # strong: 20+ of the last 28 days
  strong_known_min: 21       # ... with 21+ days known
  strong_weeks_window: 4     # site only: weekly outlier scores shown

movers:
  min_gain_24h: 1000
  old_age_days: 91
  hide_new_days: 7

fallback:
  ratio_min: 2.0
  baseline_sample: 30
  baseline_min: 5
  baseline_min_age_days: 7
  pool_min: 20

drop:
  missing_days: 2

cold_tier:
  enabled: false
  weekly_gain_below: 50
  quiet_weeks: 4
```

---

## 12. Repo structure

```
youtube-business/
├── .github/workflows/
│   ├── daily.yml                 # tests → cache restore → fetch → classify → JSON → cache save → stamp → Pages → health check
│   └── publish-topics.yml        # Phase 5 (not built yet): add topics.json from the topics branch and redeploy
├── config/
│   ├── channels.csv              # from the Tracker sheet (130 channels)
│   └── settings.yaml             # all thresholds (section 11)
├── scripts/
│   ├── resolve_channels.py       # once: handles → channel IDs, writes back to channels.csv
│   ├── db.py                     # schema, migrations, purge
│   ├── youtube.py                # API client, batching, quota counter, retries
│   ├── fetch.py                  # steps B–I (backfill, channels, uploads, snapshots, drop, purge); --check = health check
│   ├── classify.py               # step J (section 7)
│   ├── build_site_data.py        # step K: every site JSON file, meta.json with run history
│   ├── links.py                  # section 17: description and link analysis
│   ├── channelytics.py           # section 18: one JSON file per channel
│   ├── shot.py                   # local only: screenshot a page of the local site (headless Edge)
│   ├── fetch_site_data.py        # Phase 5: download site JSON → local/topic_input.json
│   └── push_topics.sh            # Phase 5: force-push topics.json + trigger publish-topics.yml
├── site/
│   ├── index.html  rising.html  evergreen.html  strong-evergreen.html
│   ├── promoted.html  videos.html  channels.html  channel.html  video.html
│   ├── links.html  topics.html
│   └── assets/ app.js  style.css
├── tests/
│   ├── test_classify.py          # synthetic snapshots → expected tags
│   ├── test_links.py             # link types, coupons, emails, WhatsApp
│   ├── test_channelytics.py      # views gained, promotions, contacts
│   └── test_phase1.py  test_phase2.py  test_site_data.py
├── docs/
│   ├── roadmap.md                # this file
│   └── cron-setup.md
├── .gitignore                    # *.sqlite, site/data/, _site/, local/, .env
└── README.md
```

---

## 13. Workflow outline (`daily.yml`)

The file itself is the reference; the steps, in order:

1. Checkout, Python 3.12, `pip install -r requirements.txt`.
2. **Unit tests** (`python -m unittest discover -s tests`): a failing test stops the run before any API call.
3. **Restore database** from the Actions cache (`radar-db-<run id>-<attempt>`, falling back to the newest `radar-db-`). A missing cache is reported as a warning and starts a full backfill.
4. **Fetch** (`fetch.py`, uses the `YOUTUBE_API_KEY` secret), **Classify**, **Build site data**.
5. **Save database** to the cache, even if a later step fails. Older caches are deleted, keeping the newest 2.
6. **Stamp asset versions:** `assets/app.js` and `assets/style.css` become `…?v=<short commit>` in every page, so browsers load a new release at once instead of a copy up to 10 minutes old.
7. Upload the `site/` folder and **deploy Pages**.
8. **Health check** (`fetch.py --check`): fails the run when the quota ran out or more than 2% of active videos have no snapshot in the last 26 hours. The site is already deployed; the failed run makes GitHub email the repo owner.

Concurrency group `radar` (no overlapping runs), timeout 60 minutes, permissions: read contents, write Pages, write Actions (cache cleanup). No commits and no artifact.

---

## 14. Phases and tasks

**Status, 2026-12-08:** Phases 0 to 4c, Channelytics (4d) and the site polish (4e) are built, tested and live. Phase 4f (daily checks and 24 h movers) is built and tested (96 unit tests run in every workflow). The first daily runs are in; several "done when" checks need days of data (three runs in a row, plausible tag counts, the 50-video hand check of link types). Phase 5 starts after 2026-12-15, once a week of snapshots exists.

### Phase 0: setup
- [x] Create repo `youtube-business` (public code). Pages source: **GitHub Actions**.
- [x] Add `YOUTUBE_API_KEY` secret from a **new Google Cloud project** for this tool, so its 10,000 daily units aren't shared with News Hub. Separate tools may use separate projects; one tool must not be split across several.
- [x] Add `config/channels.csv` (provided with this roadmap).
- [x] `resolve_channels.py` (one time):
    - For each row with a `handle` and no `channel_id`, call `channels.list?forHandle=@handle&part=id,snippet,statistics,contentDetails` (1 unit each, ~111 calls).
    - Write back only identifiers: `channel_id` and `uploads_playlist_id` (`contentDetails.relatedPlaylists.uploads`, normally `UC…` → `UU…`). Do **not** write subscribers, video counts or other statistics into `channels.csv`, because the CSV is committed to git; statistics go only into the database.
    - Skip rows that already have a `channel_id` (19 today), so re-running is safe and costs nothing.
    - Report handles that return no channel, or whose title doesn't match the `name` column, for a manual check.
    - From then on, every call uses `channel_id` only (`channels.list?id=` in batches of 50); handles are kept just for display.
- [x] cron-job.org job: daily 00:30 UTC (06:00 IST) → `workflow_dispatch` on `daily.yml`.
- **Done when:** all 130 rows have a `UC…` channel ID.

### Phase 1: database and backfill
- [x] `db.py` schema (section 5), with indexes on `(video_id, snap_time)` and `(channel_id, published_at)`.
- [x] `youtube.py`: batching of 50, retries with backoff, a quota counter that stops at `quota_stop_at`.
- [x] Backfill all uploads playlists and video details. Resumable: a half-finished backfill continues next run.
- **Done when:** the DB holds ~80,600 videos with one snapshot each, and the quota used is logged.

### Phase 2: daily pipeline
- [x] Daily channel refresh (statistics and About text), daily new uploads, daily snapshot of all videos.
- [x] Missing → drop after 2 days. Channels removed from the CSV → delete their videos.
- [x] Purge everything older than 29 days.
- [x] Workflow with cache and Pages deploy (section 13). No artifact (section 16, item 2).
- **Done when:** three consecutive daily runs succeed, the cache is restored each time, and no commit is created.

### Phase 3: classification
- [x] `classify.py` implementing section 7, with all values from `settings.yaml`.
- [x] Unit tests with synthetic snapshot series: a clear trending case, a rare-uploader fallback, an evergreen with no recent uploads, a live stream skipped, a Short compared only with Shorts.
- **Done when:** tests pass and a real run produces plausible counts (expect dozens of trending and a few hundred evergreen, not thousands).

### Phase 4: site
- [x] `build_site_data.py` writes the four JSON files plus `meta.json` (run time, quota used, counts).
- [x] Outlier score for every video daily (`VIDEO_SCORES`), section 7.5.
- [x] Pages 1–9 in section 9, each sorted by outlier score descending by default, with the sorts and filters in 7.5.
- [x] "Data as of" on every page.
- **Done when:** all pages load in under 2 s with the full dataset, and filters work on mobile.

### Phase 4b: promoted videos (iteration 1)
- [x] Store `has_paid_promotion`, `description`, `description_hash`, `first_link`, `first_link_domain` from the daily `videos.list` call.
- [x] First-link extraction: the first `https?://` URL in the description; strip trailing punctuation; lower-case the host; drop `www.`.
- [x] `promoted.json` and `promoted.html` (section 9), with the by-domain summary.
- [x] `video.html` detail page with the metric tiles and the 28-day VPH chart (section 9A).
- **Done when:** the promoted page lists every flagged video with a first link where one exists, and the counts match a manual spot-check of 10 videos.

### Phase 4c: description and link analysis (section 17)
- [x] `scripts/links.py`: every URL and @mention in each stored description, with its position, line and heading; typed by rules (section 17). No API calls, no requests to the linked sites.
- [x] Repeat rate per channel: footer ("standing") links, the creator's own sites and profiles, hero videos.
- [x] Site files: `links/<type>.json` (one row per site, profile or linked video) and `links/<type>-<n>.json` (one row per channel and URL, packed into files of about 250 KB, loaded on click); typed link list in `videos/<id>.json`; promoted videos get their most likely promotion link.
- [x] `links.html` with ten tabs (coupons and emails added later), Copy for an LLM, Download .txt / .csv (one item or a whole tab).
- **Done when:** a hand check of 50 random videos agrees with the type given to their links in most cases, and the Short links tab lists each short link once.

### Phase 4d: Channelytics (section 18)
- [x] Schema v3: About text and join date, refreshed daily.
- [x] `scripts/channelytics.py`: views gained (24 h, 7 d, 28 d), content and frequency, promotions with coupon codes, standing links, own contacts.
- [x] `channel.html` with five tabs: Overview, Promotions, Their links, Videos, Promoted videos. Every channel name links to it.
- [x] Emails (also hidden forms) and WhatsApp numbers in the link analysis; Emails tab on the Links page; own email on the Channels list.
- **Done when:** the 24 h, 7 d and 28 d windows fill in (from 2026-12-09, about 2026-12-15 and 2027-01-05) and look plausible against an outside estimate (Social Blade or vidIQ).

### Phase 4e: site polish
- [x] Light and dark theme, with Auto following the device.
- [x] Asset versions stamped on every deploy (no stale `app.js` after a release).
- [x] Run history on the Channels page (`channels.html#runs`).
- [x] Failure alert: the health check fails the run, and GitHub emails the owner.

### Phase 4f: daily checks and 24 h movers (section 7.6)
- [x] Daily gains for every video (up to 28), and the per-day yardstick from the channel's new uploads.
- [x] Evergreen needs 4+ beaten days of the last 7; strong evergreen 20+ of the last 28 (replaces 3 of 4 weekly tags).
- [x] Schema v4: `m1`, `share`, `xr`, `d7`, `k7`, `d28`, `k28` in `VIDEO_SCORES`.
- [x] `movers.json` and `movers.html` with the Show filter (All, Old beating new, Hide new uploads); "Days beating new" on the Evergreen pages.
- **Done when:** after about 2026-12-15, the Evergreen list holds steady videos (spot-check 10: most show 5+ of 7 days), and "Old beating new" lists real old videos, not only one-day spikes.

### Phase 5: manual topics (option A), after 2026-12-15
- [ ] `fetch_site_data.py`: downloads the site JSON into `local/` and builds `local/topic_input.json`.
- [ ] `docs/topic-session.md`: instructions for Claude Code (clustering rules, the "2+ channels" signal, output schema).
- [ ] `schemas/topics.schema.json` and validation.
- [ ] `push_topics.sh`: orphan `topics` branch, single commit, force-push, then `gh workflow run publish-topics.yml`.
- [ ] `publish-topics.yml`: restore `radar.sqlite` from cache (no API calls, no cache save), rerun `build_site_data.py`, add `topics.json`, redeploy Pages; hide topics older than 30 days. Shares the `radar` concurrency group with `daily.yml`.
- [ ] Daily workflow also copies `topics.json` from the `topics` branch into each deploy.
- **Done when:** one local session puts topics on `topics.html` within a few minutes, with no data committed to `main`.

### Phase 6: hardening (optional)
- [ ] Cold tier (section 6) if quota gets tight.
- [x] Failure alert: done in Phase 4e (health check step).
- [x] `meta.json` history: last 14 runs and tags per day, on the Channels page (Phase 4e).
- [ ] Site behind Cloudflare Access: planned, see section 19 (Cloudflare Pages deployment plan).
- [ ] Early tracking: a 3-hourly workflow for videos under 48 hours old (section 9A), if you want the first-day curve.

---

## 15. Compliance checklist (YouTube API Developer Policies)

- [x] Statistics (views, likes, comments, subscribers) stored **29 days at most**, then deleted.
- [x] Video and channel metadata refreshed at least every 30 days (daily here).
- [x] Deleted or private videos removed within 2 days.
- [x] No API data committed to git. The DB lives in the Actions cache only.
- [ ] The `topics` branch is force-pushed (no history) and regenerated or cleared at least every 30 days.
- [x] Every page shows the data time.
- [x] Raw gains are shown next to any ratio. Ratios (× channel norm) are derived metrics; acceptable for personal use, but would need YouTube's audited permission if this ever became a public product.
- [x] API key only in GitHub Secrets (and a local `.env`, git-ignored). One Google Cloud project.
- [x] No `search.list`. No downloading of video or thumbnail files.

---

## 16. Open decisions (current iteration)

1. **Site visibility.** Open. Today the site is a public GitHub Pages URL. Since it now lists creators' emails and WhatsApp numbers, a login is advisable. The simplest route: move hosting to Cloudflare Pages (free; the workflow deploys with `wrangler` instead of `deploy-pages`) and put Cloudflare Access in front of it (free for up to 50 users, login by a one-time code sent to an allowed email). GitHub Pages itself cannot require a login on a free plan, so Access needs the site on a Cloudflare-served domain. The Phase 5 fetch script then needs an Access service token. *Plan agreed 2026-12-08, to be done later: section 19.*
2. **Artifact visibility.** *Decided 2026-12-08: no database artifact; the Actions cache is the only copy. If it is lost, the next run backfills again (~3,400 units) and history restarts.* Background: in a public repo, the 1-day DB artifact can be downloaded by any signed-in GitHub user. If that matters, make the repo private (Pages on a private repo needs GitHub Pro) or deploy the site to Cloudflare Pages instead.
3. **Floors.** 1,000 views may be high for small Hindi channels. Consider per-language floors after two weeks of data.
4. **Cold tier.** Off at start; switch on only if needed.

---

## 17. Description and link analysis (Phase 4c)

Built in Phase 4c, ahead of the second iteration. It runs in step K over the descriptions already stored: no API units, and no requests to the linked sites.

**Goal:** for every video, find out what the description is selling: affiliate links, the creator's own products, sponsor products, booking links, or only social profiles, and who else the creator links to.

```mermaid
flowchart TD
    A[Stored description] --> B[Extract every URL and @mention<br/>with position, line and heading]
    B --> C[Type from the URL:<br/>YouTube, social, own-product, booking,<br/>affiliate network or parameters]
    C --> D[Type from the words on the line,<br/>then the heading above it]
    D --> E{Short link?<br/>bit.ly, tinyurl, geni.us ...}
    E -- words say what it is --> F[That type + short-link marker]
    E -- nothing nearby --> G[Type: short, unknown]
    F --> H[Repeat rate per channel:<br/>footer links, own sites and profiles,<br/>hero videos]
    G --> H
    C --> H
    H --> I[links/*.json, links.html,<br/>promoted link, video page list]
    G -. export .-> J[Copy / Download for an LLM,<br/>outside the pipeline]
```

### Decisions (agreed 2026-12-08)
- **Short links are never followed.** Resolving about 700,000 links would be slow, would send requests from GitHub to outside sites, and many shorteners block bots. A short link takes its type from the words around it ("Thanks to X for sponsoring: bit.ly/…" is a **sponsor** link with a **short link** marker; "Instagram: bit.ly/…" is **Social**). With no such words it stays type **short**, "unknown". To find out more, export the list (link, text around it, channel, newest video) and ask an LLM.
- **Every link, not only the first.** About 29,000 videos have ten or more links, and most sponsor lines are not the first link.
- **Repeat rate inside a channel.** A link in at least a quarter of a channel's descriptions (and 3+ videos) is part of its footer ("In most videos"). A footer site that no other channel uses is the creator's own. A YouTube video linked from 3+ of a channel's videos is a **hero video**. A social profile in the footer, or matching the channel's name, is the creator's own; any other profile or @mention is **someone else** (a guest or collaborator).
- **Filters.** Every Links tab filters by period (all time, 30, 90, 365 days of publish date), niche, language, country and channel, with exact counts from a per-channel breakdown of each item.
- **Text published.** Only the links and the line each one sits on (up to 220 characters) are published, never the whole description.
- **The paid-promotion flag stays separate.** Sponsor links in videos without the flag are "likely sponsored"; the Links page shows how many of each site's videos are declared.

### Link types

| Type | Examples of signals |
|---|---|
| Affiliate | `amzn.to`, `geni.us`, Amazon `tag=`, `?ref=`, `?via=`, `/aff/`, `/go/`, `impact.com`, `partnerstack`, `shareasale`, `awin1`, "affiliate link", "I earn a commission", "gear I use" nearby |
| Sponsor | "sponsored by" (whole word) on the link's line or heading; a sponsor named anywhere in the description ("This video is sponsored by @opusclip" claims opus.pro, even with `?via=` tracking, marked "Affiliate-tracked"); sponsor `utm_` parameters. Promo wording alone ("use code", "% off", "free trial") counts only when the video declares paid promotion and the link is not in the channel's footer; otherwise it is Affiliate, marked "Promo offer" |
| Coupon | "use code KATE20", "promo code: X", "DISCOUNT CODE: X", "coupon X" (a bare "code" needs offer words, so "source code" and "VS Code" are skipped). One row per code and brand: the brand is the link on the code's line, else the nearest link in its paragraph, else the named sponsor; on an affiliate network's subdomain (kittl.pxf.io) the subdomain. The offer ("20% off", "30 days free") is kept with it |
| Own product | `stan.store`, `gumroad`, `kajabi`, `skool.com`, `teachable`, `thinkific`, `podia`, `beacons`, the creator's own domain (matched with the channel's About link) |
| Booking or lead | `calendly`, `cal.com`, `typeform`, `forms.gle`, "book a call", "free training", "webinar" |
| Short link | bit.ly, tinyurl, goo.gl, linktr.ee, geni.us, amzn.to … Typed by the words around it when they say something; otherwise "unknown". Every short link is also listed in the Short links tab |
| Social (called People before 2026-12-08; key `people`) | Instagram, X, LinkedIn, TikTok, Facebook, Threads, Telegram, WhatsApp, Discord, Reddit … and @mentions, grouped by network and kind (profiles, posts, groups, channels, company pages, communities, servers, newsletters); each the creator's own or someone else |
| YouTube | Grouped by kind: channels, videos, Shorts, live streams, playlists, other YouTube pages (subscribe, search …). A video linked from 3+ of a channel's videos is its hero video. Channel links are matched to the tracked channels by id and handle: shown by name, marked as the creator's own or as another tracked channel |
| Other | Anything unmatched |

### Notes
- **Products shown with YouTube Shopping** (the product shelf) are not in the Data API. Only links written in the description can be analysed.
- **The paid-promotion flag is self-declared.** Sponsor-signal phrases in the description will catch some undeclared sponsorships; mark those as "likely sponsored", not as declared.
- **Resolving shorteners** is not done (decision above). If it is ever needed, do it in the local session, rate-limited and cached, never in the daily run.
- **Abhi's existing affiliate-link and pinned-comment tooling** may cover much of this. Check whether it can be reused before building new rules.
- **Pinned comments** often carry the main offer. They need `commentThreads.list` (1 unit per video), so only for tagged or promoted videos. Decide in that iteration.
- **Compliance:** descriptions and links are API data. They follow the same rules: refreshed daily, gone within 2 days of a video disappearing, never committed to git.

### Possible pages
- **Promoted, by type:** affiliate vs sponsor vs own product.
- **Sponsor leaderboard:** brands sponsoring the most videos in the niche, with channel count and total 7-day gain of those videos.
- **Offer map:** what each channel sells (course, community, coaching, tools) from its own-product links.

## 18. Channelytics (channel.html)

One page per channel, opened from the Channels list or any channel name: `channel.html?id=<channel id>`.
Data: `site/data/channels/<id>.json`, written by `scripts/channelytics.py` during the site build.

| Tab | Contents |
|---|---|
| Overview | Header (name, handle, niche, language, country, join date, subscribers, total views, videos); About text (first 300 characters, "more" for the rest); views gained in 24 h, 7 d and 28 d with the change against the window before; average per day; subscriber change in 7 days; content and frequency; uploads per month (24 months); the 5 videos that drove the most views; money-at-a-glance cards |
| Promotions | One row per brand or link (sponsor, affiliate, own product, booking, short link). Coupon codes join the row of their brand (same site name); a code with no brand row stays a coupon row. Filters: type, period, "new only" (first seen in the period), sort, search; CSV. Click a row for its videos and the line each link sits on |
| Their links | Standing links (in 25%+ of the channel's descriptions, 3+ videos), grouped: socials, YouTube, website and own products, booking, standing deals |
| Videos | Every tracked video with views gained in 24 h and 7 d, tag, promotion types; filters for format and promotion |
| Promoted videos | Videos with YouTube's paid-promotion flag, with what each description promotes (sponsors first, with codes) |

A **Contact** strip under the About text shows the channel's own emails and WhatsApp numbers only; Their links lists them with their share of videos. Other people's emails found in the channel's descriptions (guests, sponsors, companies) stay on the Links page, Emails tab, filterable by channel. The Channels list shows each channel's own email under its name.

**Views gained (estimate).** The sum of every tracked video's view change between the snapshot of the latest local day and the one N days before. A video with no snapshot on the first day counts all its views if it was published that day or later. A window needs a snapshot from its first day: until then it shows how many more days it needs. Retention is 29 days (under YouTube's 30-day limit), so the 28-day window exists from day 29. The page carries a disclaimer: private and deleted videos are not counted and snapshot times vary by a few hours.

**About text.** `channels.description` and `channels.published_at` (schema v3) come from the `snippet` of the channels.list call already made for statistics, now refreshed daily (`channel_refresh_days: 1`, about 3 units a day). A channel without About text yet is refreshed on the next run whatever the date. The About-page links are not available from the API; the Their links tab is the closest match.

**Short links.** A sponsor's short links get a row each (each is a different deal); affiliate short links (gear lists, thousands on some channels) stay grouped by host.

**Emails and WhatsApp (link analysis).** `links.py` type `email`: addresses in the text, also hidden forms ("name [at] site [dot] com", "name (at) site.com"); a run-on address ("site.comthanks") is cut back to a common TLD. Markers: Own (in most of the channel's videos, or matching its name), Someone else, Business inquiries (business, collab, sponsor, booking wording on the line or its heading). A line holding an email is never a heading. WhatsApp: wa.me and api.whatsapp.com/send?phone= links, and a phone number on a line saying WhatsApp, each number its own Social item (`s:whatsapp:contacts:<number>`). The Links page has an Emails tab.

---

## 19. Cloudflare Pages deployment plan (future: private site)

**Status:** planned, agreed 2026-12-08, not started. The owner already has a Cloudflare account.

**Why:** the site now lists creators' emails and WhatsApp numbers. On GitHub's free plan, Pages is always public, even from a private repo; a password typed into the page would not protect the JSON files. So the site moves to **Cloudflare Pages** with **Cloudflare Access** in front of it.

**What changes:** only where the built `site/` folder is uploaded. GitHub Pages is not used at all: the daily run builds `site/` on the GitHub runner as today and uploads it straight to Cloudflare Pages. Fetching, classification, the cache, the tests and the site code stay the same.

```
TODAY   cron-job.org ─► GitHub Actions ─► build site/ ─► GitHub Pages ─────────────────────────► anyone with the link
AFTER   cron-job.org ─► GitHub Actions ─► build site/ ─► Cloudflare Pages ─► Cloudflare Access ─► allowed emails only
                                                         GitHub Pages: switched off
```

```mermaid
flowchart LR
    CRON["cron-job.org<br/>06:00 IST"] -->|workflow_dispatch| GHA["GitHub Actions<br/>daily.yml"]
    CACHE[("Actions cache<br/>radar.sqlite")] <--> GHA
    GHA <-->|Data API| YT[("YouTube")]
    GHA -->|"wrangler pages deploy site/"| CFP["Cloudflare Pages<br/>youtube-business.pages.dev"]
    CFP --- ACC{"Cloudflare Access<br/>email + one-time code"}
    ACC -->|allowed| YOU(["Owner, browser"])
    ACC -.->|blocked| OTHER(["Anyone else"])
    TOPIC["Phase 5 fetch script"] -->|service token| ACC
```

### What lives where

| Thing | Where | Who can see it |
|---|---|---|
| Code, `channels.csv`, docs | GitHub repo (stays **public**) | Anyone: no data in it |
| Database | GitHub Actions cache | Only the repo's workflows |
| `YOUTUBE_API_KEY`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | GitHub Secrets | Nobody after saving |
| Site files (HTML, JS, JSON with emails) | Cloudflare Pages | Only people Access lets in |
| Allowed emails, login sessions | Cloudflare Access (dashboard) | Owner |

**Login data:** none is stored by this project. There are no passwords: Access emails a one-time code to an allowed address and keeps the session in a browser cookie (24 h by default). The allowed list is a set of emails in the Cloudflare dashboard; adding or removing a person needs no code change.

### Free-plan limits (checked against the site on 2026-12-08; confirm on Cloudflare's pricing page when starting)

| Limit (free) | Site today | Note |
|---|---|---|
| 20,000 files per deployment | 3,995 | `videos/*.json` (~3,700) grows with tagged videos; bundle them if it ever nears the limit |
| 25 MB per file | largest `all_videos.json` 10.5 MB | split it if it nears the limit |
| 500 deployments a month | ~30–40 | one a day plus manual runs |
| Bandwidth, requests (static files) | – | unlimited |
| Access: 50 users | 1 | |

### Steps

| # | Who | Step |
|---|---|---|
| 1 | Owner | In Cloudflare: create a Pages project `youtube-business` (Direct Upload), and an API token with **Cloudflare Pages: Edit**. Note the account ID |
| 2 | Owner | Add GitHub secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` |
| 3 | Claude | `daily.yml`: replace `upload-pages-artifact` + `deploy-pages` with `cloudflare/wrangler-action` running `pages deploy site --project-name=youtube-business --branch=main`; drop the `pages: write` and `id-token: write` permissions and the `github-pages` environment. The version stamp and health check stay |
| 4 | Owner | Cloudflare Zero Trust → Access → add a self-hosted application for **both** `youtube-business.pages.dev` and `*.youtube-business.pages.dev` (every deployment also gets its own address, e.g. `abc123.youtube-business.pages.dev`, which must be covered too). Policy: allow the owner's email; login method: one-time PIN |
| 5 | Owner + Claude | Run the workflow; check the site opens only after login, and that a deployment address is blocked without login |
| 6 | Owner | Turn off GitHub Pages (Settings → Pages), so the old public address stops serving data. Update bookmarks to the new address |
| 7 | Claude | Update README, section 3 diagram, section 13 and the compliance list; `docs/cron-setup.md` is unchanged |
| 8 | Later (Phase 5) | Access service token for `fetch_site_data.py`, stored in `.env` |

**Optional:** delete old deployments after a few days (Cloudflare keeps every one), with a scheduled cleanup or by hand.

**Done when:** the site opens only for allowed emails, every deployment address is behind Access, GitHub Pages is off, and the daily run deploys to Cloudflare without manual steps.

## 20. Niches (29 Dec 2026)

Every channel has **one main niche** and sometimes **one second niche**. The ten niches, their names and what they cover are in `config/niches.csv`.

- **Stored** in `config/channels.csv` (`niche`, `niche_also`, `status`) and, in the database, as links: `channel_niches(channel_id, niche, is_main)`. A channel and its videos are fetched and stored once.
- **Niche bar** on every list page: one niche, several, or all; "Include related channels" adds channels with it as their second niche; active / inactive channels. The choice is in the URL (`?niche=ads_marketing,ai_video_content&related=1&status=active`, `?niche=all`) and in every link between pages. A page opened without one starts on `youtube_for_business`.
- **Filter first, then rank.** Each page keeps only the chosen channels and sorts those. A video's score compares it with its own channel only, so it is the same in every niche. The age shape (section 7.7) is still learned from all channels. Movers opens sorted by "vs new uploads", All videos by the 7-day gain.
- **Counts** in the menu and on the Links tabs are added up for the choice (`counts_c` and `links_n` in `meta.json`).
- **Trending** needs 1,000+ views and leaves out videos whose 24 h gain is known and is 0 (`trending.min_views`, `trending.skip_zero_gain`).
- **A channel taken off the list** is no longer fetched or shown (`active=0`), but its stored data stays. Its statistics still age out after 29 days, like all statistics (section 15).
- `config/blocked_channels.csv`: channels that must never be added; the daily run skips them.
- **Strong evergreen is a tag, not a page** (29 Dec 2026): 397 of 406 evergreen long videos were also strong. The Evergreen page shows both day counts (7 and 28) and filters by the tag; `strong-evergreen.html` forwards there.
