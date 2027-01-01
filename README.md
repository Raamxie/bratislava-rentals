# Bratislava Rental Finder

A personal tool that collects rental listings in Bratislava, filters
and scores them against a set of criteria, and presents them in a
browser dashboard. The all-in price (rent + utilities) is shown first,
and every kept listing's detail page is verified live before it is
stored, so dead links do not accumulate.

Live dashboard: https://raamxie.github.io/bratislava-rentals/

## Sources

| Source | How it runs |
| --- | --- |
| [nehnutelnosti.sk](https://www.nehnutelnosti.sk) | Scraped by GitHub Actions every 5 minutes |
| [bazos.sk](https://www.bazos.sk) | Scraped by GitHub Actions every 5 minutes |
| Facebook groups | Local, logged-in collector (`scripts/fb_collect.py`) |
| Facebook Marketplace | Local, logged-in collector (`scripts/fb_collect.py --marketplace`) |

Facebook has no public search API for groups or Marketplace, so the
Facebook collector runs only on a local machine with a headed browser
and a manually logged-in account. It harvests the JSON the page itself
loads while scrolling, drops seller names and phone numbers, and feeds
posts through the same filters and scoring as the other sources. The
dashboard also accepts manual paste-imports of Facebook posts as a
fallback.

## How it works

1. Scrapers fetch search results from each source.
2. Listings are filtered by the criteria in `config.yaml` (budget,
   layout, availability window) and de-duplicated across sources.
3. Each kept listing's detail page is checked for liveness; HTTP
   404/410 responses and not-found pages are dropped, while transient
   errors (timeouts, 5xx) keep the listing.
4. Listings are scored (all-in price weighted above base rent,
   furnished and layout preferred) and merged into
   `data/listings.json`, preserving first-seen timestamps.
5. The dashboard is rebuilt from `data/listings.json` and published
   to GitHub Pages. New matches can be sent to Discord via webhook.
   After each commit, the forum Worker is also asked to check whether
   any saved listing has changed (price, availability, dead link, …)
   and post a follow-up message in its forum thread.

## Setup

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium   # only for the Facebook collector
```

## Usage

Local dashboard (includes manual search runs and Facebook paste-import):

```powershell
.venv\Scripts\python -m app.main
```

Open http://127.0.0.1:8000. To also create Discord forum posts from
the local dashboard, put the Worker's public URL in `.env`:
`FORUM_PROXY_URL=https://…workers.dev` (see
[`worker/README.md`](worker/README.md)). Without it, saving works
locally only.

Single search from the command line (this is what GitHub Actions runs):

```powershell
.venv\Scripts\python scripts\run_once.py
```

Facebook collection (headed browser, log in manually when prompted;
the session is kept in the gitignored `data/fb_profile/`):

```powershell
.venv\Scripts\python scripts\fb_collect.py --marketplace
```

Build the static dashboard locally:

```powershell
.venv\Scripts\python scripts\build_static.py
```

Set `FORUM_PROXY_URL` in the environment first if the built Pages
site should post to Discord; otherwise Save buttons stay local-only.

Manually trigger the forum update check (normally run by GitHub
Actions after each commit; needs `FORUM_PROXY_URL` and
`FORUM_PROXY_SECRET`):

```powershell
.venv\Scripts\python scripts\check_forum_updates.py
```

Tests:

```powershell
.venv\Scripts\python -m pytest
```

## Configuration

Criteria live in `config.yaml`: budget, layout preferences, move-in
window, scoring weights, source toggles, and notification settings.
Saved/hidden state in the local dashboard is stored in
`data/user_state.json` (gitignored); the static dashboard keeps it in
browser localStorage instead.

Environment variables (copy `.env.example` to `.env` locally; in
GitHub Actions they are repository secrets):

| Variable | Where | Purpose |
| --- | --- | --- |
| `DISCORD_WEBHOOK_URL` | `.env` / Actions secret | New-match webhook alerts (optional). |
| `FORUM_PROXY_URL` | `.env` / Actions secret | Public `*.workers.dev` URL of the forum Worker. Baked into the static Pages build; also used by local dashboard saves. |
| `FORUM_PROXY_SECRET` | `.env` / Actions secret | Shared secret authenticating `/internal/check-updates`. Never exposed to the browser. |

## Deployment

`.github/workflows/scrape.yml` runs every 5 minutes (and on push to
`main`): it scrapes the cloud sources, rebuilds the static dashboard
into `docs/` (with `FORUM_PROXY_URL` baked in), commits the refreshed
data, and then runs the forum update check against the just-pushed
`data/listings.json`. GitHub Pages serves `docs/` from `main`. The
update check is non-fatal, so a Worker outage never blocks a scrape.

Discord notifications are enabled by setting
`notifications.discord_enabled: true` in `config.yaml` and providing
the webhook as `DISCORD_WEBHOOK_URL` in `.env` locally or as a
GitHub Actions secret. The webhook is never committed.

### Discord forum posts (favourites)

Saving a listing creates a forum post (title, link, photo, price/layout/
availability fields, and forum tags) in a Discord forum channel, and later
scrapes post follow-up messages when a saved listing changes price,
availability, or dies. This needs a **bot**, not a webhook — webhooks
cannot create forum threads — and a tiny Cloudflare Worker (free tier,
no card) that holds the bot token. Setup, secrets, and the endpoint
contract are in [`worker/README.md`](worker/README.md). The dashboard
calls the Worker via the public `FORUM_PROXY_URL`; GitHub Actions calls
its `/internal/check-updates` endpoint with `FORUM_PROXY_SECRET` after
each scrape. Unsaving leaves the forum post alone. Only structured
fields are posted — raw descriptions (which can contain phone numbers)
are not.

How it behaves:

- **Deduped by `source:id`.** Saving the same listing twice returns the
  existing thread instead of posting again. The dashboard disables the
  Save button while a post is in flight to reduce races.
- **Tags are applied from the start**, resolved by tag *name* against
  the channel's live tag list, so a channel missing some tags still
  works and newly added tags pick up automatically. Priority order
  (Discord allows at most 5 per post): district → layout
  (`Primary` / `Fallback` / `Layout ?`) → `Available now` → furnished
  → source (`nehnutelnosti`, `bazos`, `reality`, `facebook`).
- **Updates are follow-up messages** in the existing thread, never
  edits of the original post. Only meaningful fields are diffed
  (price, all-in, utilities, area, rooms, layout, district, furnished,
  availability, photo, link, verified) — score/reasons churn is
  ignored. At most one update per listing per hour; a listing that
  disappears from the feed gets one "no longer in the feed" message,
  and a "back in the feed" message if it returns.
- **Switching forum channels** is just re-running
  `wrangler secret put DISCORD_FORUM_CHANNEL_ID` with the new
  channel's ID — no redeploy needed.

## Notes

- Requests are polite: one request per page with delays between
  pages, a browser User-Agent, and no paid APIs or services.
- Listings belong to their source sites; this project only links to
  them.
