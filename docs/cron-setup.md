# Setup: GitHub and cron-job.org (Phase 0)

These steps are done in a browser or with `gh`; nothing here runs in code.

## 1. GitHub Pages source

Repo → **Settings → Pages → Build and deployment → Source: GitHub Actions**.

## 2. API key secret

The key comes from a **new Google Cloud project used only by this tool** (YouTube Data API v3 enabled).

```powershell
gh secret set YOUTUBE_API_KEY --repo imgabhijit/youtube-business
```

Paste the key when asked. Or use Repo → Settings → Secrets and variables → Actions → New repository secret.

## 3. Daily trigger on cron-job.org

The workflow `daily.yml` arrives in Phase 2. Create this job now and leave it **disabled** until then.

1. Create a fine-grained GitHub token: <https://github.com/settings/personal-access-tokens/new>
   - Repository access: only `imgabhijit/youtube-business`
   - Permissions: **Actions: Read and write** (nothing else)
2. On cron-job.org, create a job:
   - URL: `https://api.github.com/repos/imgabhijit/youtube-business/actions/workflows/daily.yml/dispatches`
   - Schedule: every day at **00:30 UTC** (06:00 IST)
   - Request method: `POST`
   - Headers:
     - `Accept: application/vnd.github+json`
     - `Authorization: Bearer <your token>`
     - `X-GitHub-Api-Version: 2022-11-28`
   - Body: `{"ref":"main"}`
3. Once `daily.yml` exists, enable the job and use **Test run**. A success returns HTTP **204**, and a run appears under the repo's Actions tab.

The token expires; set a reminder to renew it.
