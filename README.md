# Bratislava Rental Finder

Finds rental flats in Bratislava (≤ €1000, two of you, each with their
own room, furnished preferred, flexible February 2027 move-in) and
shows them in a local browser dashboard.

## Phase 1 (current): local MVP

Sources: nehnutelnosti.sk and bazos.sk (automated), plus Facebook
group/Marketplace posts via manual paste-import in the dashboard
(see "Facebook" below). Layout, furnished status, utilities,
district and availability are extracted from listing descriptions.
Every kept listing's detail page is verified live before storing:
dead links (HTTP 404 / not-found pages, e.g. stale index entries) are
dropped, while transient errors (timeouts, 5xx) keep the listing.
Discord notifications are built but disabled until a server exists.

### Setup

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### Run the dashboard

```powershell
.venv\Scripts\python -m app.main
```

Open http://127.0.0.1:8000 and press **Run search now**. Results are
stored in `data/listings.json`; saved/hidden state is kept separately
in `data/user_state.json` (gitignored).

### Run once from the CLI

```powershell
.venv\Scripts\python scripts\run_once.py
```

### Tests

```powershell
.venv\Scripts\python -m pytest
```

## Criteria

Edit `config.yaml`. Current defaults: base rent ≤ €1000 (hard),
rent + utilities ≤ €1000 preferred, all districts, available
immediately to 2027-03-01, layout primary `2+1` / `3+`, fallback
`2+kk`, exclude `1+1`, `1+kk` and garsonky. Furnished is preferred,
not a hard filter.

## Roadmap

1. **Phase 1 (done):** local dashboard, nehnutelnosti.sk, filters/scoring.
2. **Phase 2 (done):** bazos.sk scraper, cross-source dedupe, Facebook
   manual paste-import (group posts + Marketplace).
3. **Phase 3:** GitHub Actions every 4 hours + GitHub Pages static
   dashboard + Discord webhook notifications.
4. **Phase 4:** reality.sk, price history, polish.

## Facebook (groups + Marketplace)

Automated Facebook scraping is not viable here: Meta removed the
Groups API in 2024, Marketplace has no public search API, pages are
login-walled, and the remaining third-party APIs are paid. So the
dashboard has an **"Add from Facebook"** form: open the post in your
own browser, copy the text (and URL if available), paste it, and it
is parsed, filtered and scored like any other listing. Re-pasting
the same text is a no-op (id = hash of the post text).

## Notes

- Scraping is polite: one request per page, delay between pages,
  browser User-Agent, no paid APIs. Listings belong to the source
  sites — this app only links to them.
- Never commit `DISCORD_WEBHOOK_URL`; use `.env` locally or a
  GitHub Actions secret.
