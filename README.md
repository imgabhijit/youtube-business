# YouTube Business Radar

A personal research portal for **165 YouTube channels** in the "grow a business with YouTube, content, AI and automation" niche (English). Once a day it takes a snapshot of every video of every channel (about 87,000) and publishes a static website that answers four questions:

| Question | Where |
|---|---|
| **What is working right now?** New videos beating their channel's normal pace | Trending, Rising |
| **What keeps working?** Old videos still pulling more views than the channel's new uploads, day after day | Evergreen, Strong evergreen |
| **What moved today?** Videos at least a day old with 1,000+ views in 24 hours; old videos beating new uploads today | 24 h movers |
| **How does the niche make money?** Sponsors, affiliate links, coupon codes, own products, booking links, emails, WhatsApp | Promoted, Links |
| **What is one channel doing?** Views gained, upload rhythm, every promotion, own links and contacts | Channels → Channelytics |

Site: <https://imgabhijit.github.io/youtube-business/> · Full design and status: [docs/roadmap.md](docs/roadmap.md)

---

## How it works

```mermaid
flowchart LR
    CRON["cron-job.org<br/>06:00 IST daily"] -->|workflow_dispatch| GHA["GitHub Actions<br/>daily.yml"]
    CSV["config/channels.csv<br/>165 channels"] --> GHA
    CACHE[("Actions cache<br/>radar.sqlite")] <-->|restore / save| GHA
    GHA <-->|"YouTube Data API v3<br/>~1,900 of 10,000 units"| YT[("YouTube")]
    GHA -->|static HTML + JSON| SITE["GitHub Pages<br/>the site"]
    GHA -.->|run fails| MAIL["Email alert"]
    SITE --> YOU(["You, in the browser"])
```

- **No server and no data in git.** The database lives only in the GitHub Actions cache; the site is plain HTML, JavaScript and JSON files.
- **No `search.list`** and no downloads of videos or thumbnails. Only the cheap `channels`, `playlistItems` and `videos` calls.
- **Statistics are kept 29 days**, inside YouTube's 30-day limit for stored statistics.

### The daily run

```mermaid
flowchart TD
    A[Unit tests] --> B[Restore database from cache]
    B --> C{Database exists?}
    C -- no --> D["Backfill every video<br/>(~3,400 units, once)"]
    C -- yes --> E
    D --> E["Channel stats and About text<br/>(3 units)"]
    E --> F["New uploads<br/>(1 call per channel)"]
    F --> G["Snapshot every video<br/>(views, likes, comments, description)"]
    G --> H["Drop deleted videos,<br/>purge data older than 29 days"]
    H --> I["Classify: trending, rising,<br/>evergreen, strong evergreen"]
    I --> J["Build site data: lists, links,<br/>Channelytics, run history"]
    J --> K[Save database to cache]
    K --> L["Stamp asset versions,<br/>deploy GitHub Pages"]
    L --> M{"Health check:<br/>quota ok, snapshots complete?"}
    M -- no --> N[Run fails: GitHub emails the owner]
    M -- yes --> O[Done]
```

---

## How a video is judged

Every video is compared with what is **normal for its own channel**, for the same format (long videos and Shorts are never mixed). The result is the **outlier score**: 3× means three times the normal pace.

```mermaid
flowchart TD
    V[Video] --> AGE{Age}
    AGE -- "0-7 days" --> T["Trending check<br/>views per hour now"]
    AGE -- "8-90 days" --> R["Rising check<br/>views gained in 7 days"]
    AGE -- "over 90 days" --> E["Evergreen check<br/>views gained in 7 days"]

    T --> Q{"5+ earlier videos of this channel<br/>seen at the same age?"}
    Q -- yes --> CN["Channel norm<br/>compared only with its own videos"]
    Q -- no --> BL{"Channel has 5+ settled videos?"}
    BL -- yes --> CB["Channel baseline<br/>speed ÷ the channel's usual views,<br/>compared with other videos of the same age"]
    BL -- no --> SF["Subs fallback<br/>views per 1,000 subscribers (last resort)"]

    CN --> S{"Score ≥ 2× and<br/>at least 1,000 views gained?"}
    CB --> S
    SF --> S
    S -- yes --> TAG[Tagged]
    S -- no --> NT["Scored, not tagged<br/>(shown in All videos)"]
```

| Basis (shown next to every score) | Meaning |
|---|---|
| **Channel norm** | Compared only with the channel's own earlier videos at the same age. The goal for every channel |
| **Channel baseline** | Not enough same-age history yet. The yardstick is still the channel's own usual views (median of its latest 30 videos over 7 days old); only "how fast videos normally move at this age" is learned from other channels |
| **Subs fallback** | Last resort when a channel has too few videos for a baseline |
| **Old catalogue** | Evergreen check for channels with no recent uploads: the video must beat 3× its own back catalogue |

Channels that upload 5 or more videos a month (per format) move to **Channel norm** within 1–4 weeks on their own. Slower uploaders stay on **Channel baseline**, because 29 days of snapshots never hold 5 of their videos at the same age.

### Evergreen: steady, not one spike

A 7-day total can come from a single spike day (a share, an embed). So old videos are also checked **day by day**: on each day, did the video gain at least as many views as the channel's new uploads (median of its 8–90-day-old videos, same format) gained **that same day**? A missed daily run counts as unknown, never as a fail.

```mermaid
flowchart LR
    S["Daily snapshots<br/>(29 kept)"] --> G["Views gained per day<br/>up to 28 per video"]
    G --> Y["Yardstick per channel and day:<br/>median of its new uploads"]
    G --> B{"Old video:<br/>gain ≥ yardstick that day?"}
    Y --> B
    B --> E["<b>Evergreen</b><br/>weekly rule + beat 4 of last 7 days"]
    B --> SE["<b>Strong evergreen</b><br/>beat 20 of last 28 days"]
    G --> M["<b>24 h movers</b><br/>today's gain ÷ median of new uploads,<br/>share of the channel's day"]
    Y --> M
```

```
new uploads ≈ 1,430 a day     Mon     Tue   Wed   Thu   Fri   Sat   Sun   week     days beaten
Video A (one spike)         10,000    300   300   300   300   300   300   11,800   1 of 7  → not evergreen
Video B (steady)             1,600  1,700 1,500 1,800 1,600 1,700 1,900   11,800   7 of 7  → evergreen
```

**24 h movers** lists videos at least 24 hours old with 1,000+ views in the last 24 hours (younger ones are on Trending). **Outlier = the video's 24 h views ÷ the median 24 h views of the channel's uploads aged 8–90 days** (same format): median 100, video 200 → 2×. *Old beating new* = over 90 days old and 1× or more: an early evergreen signal, the same day. It also shows the video's **share of the channel's day**.

---

## How the money signals are found

```mermaid
flowchart LR
    D["Stored description"] --> X["Every URL, @mention,<br/>email and WhatsApp number,<br/>with its line and heading"]
    X --> TY["Type from the link itself<br/>(amzn.to, stan.store, calendly ...)"]
    TY --> W["Type from the words around it<br/>('sponsored by', 'use code', 'affiliate')"]
    W --> REP["Repeat rate per channel:<br/>in 25%+ of its videos = the channel's own"]
    REP --> OUT["Links page, Promoted page,<br/>Channelytics"]
```

| Links tab | What it holds |
|---|---|
| Sponsors | Brands paying for a video ("sponsored by", named sponsors, sponsor tracking tags) |
| Affiliate | Commission links: Amazon tags, `?ref=`, affiliate networks, "gear I use" lists |
| Coupons | Discount codes with their brand and offer ("use code KATE20 for 20% off") |
| Emails | Addresses in descriptions, also hidden forms ("name [at] site [dot] com"); own, someone else's, business inquiries |
| Own products | Courses, communities, stores: stan.store, gumroad, skool, the creator's own site |
| Booking & leads | Calendly, forms, "book a call", webinars |
| Short links | bit.ly, geni.us and the like, typed by the words around them (never opened) |
| YouTube | Linked channels, videos and playlists; hero videos linked from many of a channel's videos |
| Social | Instagram, X, LinkedIn, Telegram, WhatsApp, Discord ... profiles, groups and @mentions; own or someone else's |
| Other | Everything unmatched |

Only the link and the line it sits on are published, never a whole description. Every tab can be filtered and downloaded as CSV, or copied for an LLM.

---

## Site pages

| Page | What |
|---|---|
| Trending · Rising · Evergreen · Strong evergreen | Tagged videos with views, gains, views per hour, outlier score and basis; the Evergreen pages add "days beating new uploads" (of 7 or 28) |
| 24 h movers | Videos 24 h+ old with 1,000+ views in 24 hours: outlier vs new uploads, share of the channel's day. Show: All, Old beating new, Hide new uploads |
| Promoted | Videos with YouTube's "includes paid promotion" flag, and what each promotes |
| Links | The ten tabs above |
| All videos | Every tracked video, searchable and filterable, including near-misses |
| Channels | All 165 channels with views gained, uploads, sponsors and the channel's own email; **Run history** at the bottom |
| Channelytics (`channel.html?id=`) | One channel: About, views gained in 24 h / 7 d / 28 d (estimate), upload rhythm, promotions, own links and contacts, videos |
| Video detail (`video.html?id=`) | Metric tiles, views-per-hour chart over the last 28 days, every description link |
| Topics | Topic clusters from a manual Claude Code session (Phase 5, after 15 Dec 2026) |

Every page shows when its data was taken, has a light / dark theme button, and keeps explanations folded behind an ⓘ button.

---

## Repository

```
youtube-business/
├── .github/workflows/daily.yml   the daily run (diagram above)
├── config/
│   ├── channels.csv              the 165 channels: identifiers only, no statistics
│   ├── niches.csv                the ten niches (every list page has a niche selector)
│   ├── blocked_channels.csv      channels that must not be added
│   └── settings.yaml             every threshold
├── scripts/
│   ├── fetch.py                  API calls, snapshots, purge; --check = health check
│   ├── classify.py               outlier scores and tags
│   ├── build_site_data.py        every JSON file the site reads
│   ├── links.py                  description and link analysis
│   ├── channelytics.py           one JSON file per channel
│   ├── db.py · youtube.py        database schema, API client with quota guard
│   ├── resolve_channels.py       one time: handles to channel IDs
│   └── shot.py                   local screenshots of the site
├── site/                         HTML pages and assets/ (app.js, style.css); data/ is generated
├── tests/                        unit tests, run at the start of every daily run
└── docs/                         roadmap.md (design and status), cron-setup.md
```

## Running it

The daily run needs two things in GitHub: the repository secret `YOUTUBE_API_KEY`, and Pages set to deploy from GitHub Actions. The 06:00 IST trigger is set up as in [docs/cron-setup.md](docs/cron-setup.md); a run can also be started by hand from **Actions → Daily Radar → Run workflow**.

Locally:

```
pip install -r requirements.txt
python -m unittest discover -s tests          # tests
python scripts/fetch.py                       # needs YOUTUBE_API_KEY in .env
python scripts/classify.py
python scripts/build_site_data.py
python -m http.server 8765 -d site            # then open http://127.0.0.1:8765
```

`.env`, the database (`data/`) and the generated site data (`site/data/`) are git-ignored.
