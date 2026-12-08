# youtube-business

A personal research portal for 130 YouTube channels in the "grow a business with YouTube, content, AI and automation" niche. Once a day it snapshots every video of every channel (about 82,000) and publishes a static site that answers:

- **What is trending or rising?** New videos beating their own channel's normal pace.
- **What is evergreen?** Old videos still pulling more views than the channel's new uploads.
- **How does the niche make money?** Sponsors, affiliate links, coupon codes, own products, booking links, and the emails and WhatsApp contacts written in descriptions.
- **What is one channel doing?** Channelytics: views gained, upload frequency, promotions and own links, per channel.

The full design, rules and status are in [docs/roadmap.md](docs/roadmap.md).

## How it runs

```
cron-job.org (06:00 IST) → workflow_dispatch → .github/workflows/daily.yml
  tests → restore DB from the Actions cache → fetch.py → classify.py
  → build_site_data.py → save DB → deploy site/ to GitHub Pages → health check
```

- YouTube Data API v3 only, about 1,800 of the 10,000 daily units. No `search.list`.
- The SQLite database lives only in the Actions cache. **No data is ever committed.**
- Statistics are kept 29 days, under YouTube's 30-day limit.
- A run that runs out of quota or misses snapshots fails, and GitHub sends an email.
- Setup of the daily trigger: [docs/cron-setup.md](docs/cron-setup.md).

## Layout

| Path | What |
|---|---|
| `config/channels.csv` | The tracked channels (identifiers only, no statistics) |
| `config/settings.yaml` | Every threshold |
| `scripts/` | `fetch.py` (API, `--check` health check), `classify.py`, `build_site_data.py`, `links.py` (link analysis), `channelytics.py`, `db.py`, `youtube.py`, `resolve_channels.py` (one time), `shot.py` (local screenshots) |
| `site/` | Static pages and `assets/app.js`, `assets/style.css`. `site/data/` is generated and git-ignored |
| `tests/` | Unit tests, run in every workflow |

## Local use

```
pip install -r requirements.txt
python -m unittest discover -s tests
```

`YOUTUBE_API_KEY` goes in `.env` (git-ignored) for local fetches and in the repository's Actions secrets for the daily run. To view the site locally, build the data from a local database and serve `site/`, for example `python -m http.server 8765 -d site`.
