# Discord forum Worker

Bridges the (static) dashboard to a Discord **bot** so saving a listing
creates a forum post. Webhooks cannot create forum threads, so this uses
the bot REST API directly — no `discord.py`, no always-on server.

Prerequisites: Node.js 18+ (for `npx wrangler`) and a Cloudflare
account (free tier, email only, no card).

## Setup

### 1. Create the Discord bot (one-off)

1. **discord.com/developers/applications** → **New Application** →
   name it (e.g. `Rental Finder Bot`) → **Save Changes**.
2. Left sidebar → **Bot** → **Reset Token**. Keep the token private:
   it goes only into `wrangler secret put` (step 3), never into git
   or chat. Leave all Privileged Gateway Intents off — the bot only
   uses the REST API.
3. **OAuth2 → URL Generator**: scope `bot`; permissions exactly
   **View Channel, Send Messages in Threads, Create Public Threads,
   Embed Links, Read Message History**. Generate the URL, open it,
   pick your server, Authorize.
4. Enable **Developer Mode** (User Settings → Advanced) so you can
   copy channel IDs via right-click → **Copy Channel ID**.

### 2. Create the forum channel and tags

Create a forum channel (start with a test channel) and these 16 tags.
Names must match exactly — the Worker resolves tags by name from the
channel's live `available_tags`, so a channel missing some tags still
works (they are skipped) and adding tags later just works.

| Group | Tags |
| --- | --- |
| District | Ružinov, Staré Mesto, Petržalka, Nové Mesto, Rača, Dúbravka, Karlova Ves |
| Layout | Primary, Fallback, Layout ? |
| Availability | Available now |
| Furnished | Furnished, Unfurnished |
| Source | nehnutelnosti, bazos, reality, facebook |

Tag priority when a post matches more than 5: district → layout →
availability → furnished → source.

### 3. Configure and deploy the Worker

```powershell
cd worker
npx wrangler login            # browser OAuth
npx wrangler kv namespace create FORUM_KV
```

Paste the printed `id` into `wrangler.toml` (replacing
`REPLACE_WITH_KV_NAMESPACE_ID`). Then set the secrets — each command
prompts locally and hides the input:

```powershell
npx wrangler secret put DISCORD_BOT_TOKEN
npx wrangler secret put DISCORD_FORUM_CHANNEL_ID   # test channel first
npx wrangler secret put PROXY_SECRET               # long random string
npx wrangler secret put GITHUB_DISPATCH_TOKEN      # see "Scrape cron trigger" below
npx wrangler deploy
```

Deploy prints the public URL, e.g.
`https://bratislava-rentals-forum.<subdomain>.workers.dev`. Set it as
the `FORUM_PROXY_URL` GitHub Actions secret (and in local `.env`),
and the same random string as `FORUM_PROXY_SECRET`. The static
Pages build bakes `FORUM_PROXY_URL` in; Actions calls the update
check with `FORUM_PROXY_SECRET`.

To **switch to the real channel** once testing passes, just re-run
`npx wrangler secret put DISCORD_FORUM_CHANNEL_ID` with the new
channel's ID — no redeploy needed.

## Scrape cron trigger

GitHub's `schedule` event is best-effort and silently drops runs — this
repo saw zero scheduled runs for ~6 hours on a 5-minute cron while push
and manual runs worked fine. As a reliable fallback, a Worker cron
(`[triggers]` in `wrangler.toml`, `2-59/5 * * * *`) calls the
`workflow_dispatch` API for `scrape.yml` on `main` every 5 minutes
(`src/trigger.js`). The workflow's `concurrency` group makes a duplicate
dispatch (native schedule + Worker) harmless: only the newest pending
run is kept.

It needs a fine-grained PAT as `GITHUB_DISPATCH_TOKEN`: GitHub →
Settings → Developer settings → Fine-grained tokens → scoped to
**this repository only** with **Actions: Read and write** (nothing
else). Then:

```powershell
npx wrangler secret put GITHUB_DISPATCH_TOKEN   # paste the token
```

No redeploy needed — the handler no-ops (with a log line) until the
secret is set. Confirm with `npx wrangler tail` at the next tick.

## Endpoints

| Endpoint | Who calls it | What it does |
| --- | --- | --- |
| `POST /favourite` `{source, id}` | Dashboard Save buttons | Creates a forum post (deduped by `source:id` in KV) with title, link, image, price/layout/availability fields, and forum tags resolved by name. |
| `POST /internal/check-updates` | GitHub Actions after each scrape (and local `fb_collect`) | Diffs saved listings against their stored snapshots and posts a follow-up message for meaningful changes (price, availability, dead links, …). |

Responses:

- `POST /favourite` — `201` with `{ok, duplicate: false, thread_id,
  thread_url}` on creation; `200` with `duplicate: true` if the
  listing was already posted; `400` for a bad body, `404` if the
  `source:id` is not in `data/listings.json`, `500` on upstream
  errors.
- `POST /internal/check-updates` — `200` with
  `{ok, checked, updated, dead, skipped_cooldown}`, or `401` when the
  `X-Proxy-Secret` header does not match `PROXY_SECRET`.

The Worker fetches `data/listings.json` from the URL in
`LISTINGS_URL` (`wrangler.toml`; the save path caches it for 5
minutes, the update check always fetches fresh so it sees the
just-committed data). Browser requests are CORS-restricted to the
origins in `ALLOWED_ORIGINS`.

## State

Workers KV (`FORUM_KV`) holds one record per posted listing, keyed
`forum:<source>:<id>`:

```json
{
  "source": "bazos", "id": "198923632",
  "thread_id": "…", "message_id": "…", "guild_id": "…",
  "created_at": "…", "snapshot": { "…meaningful fields…" },
  "last_update_at": null, "dead_notified": false
}
```

Unsaving never touches Discord. The snapshot contains only diffed
fields (title, url, price, total_price, services, area, rooms,
layout_raw, district, furnished, availability, image_url, category,
verified) — never the raw description, score, or reasons.

## Behaviour notes

- Threads are created as `GUILD_FORUM_POST` (type 12) with the
  listing title (≤100 chars) as the thread name, a structured
  content block, and an embed carrying the link and photo.
  Threads auto-archive after 7 days.
- Update diffs post follow-up messages in the thread, never edits.
  At most one update per listing per hour; a listing that leaves
  the feed gets one "no longer in the feed" message and a
  "back in the feed" message if it returns.
- Discord `429` responses are retried once after the suggested
  delay.

## Notes / limits

- Workers Free: 100k requests/day, 100k KV reads/day, 1k KV
  writes/day, 10 ms CPU per invocation. This use (a few saves + 6
  update checks/day) is far below that. If the CPU cap ever bites
  as `listings.json` grows, the paid plan ($5/mo) removes it.
- `/favourite` has no authentication (the browser can't hold a
  secret); it only creates posts for listing keys that actually exist
  in `data/listings.json`, and KV dedup prevents repeat posts.
- The raw `description` is intentionally not posted (long, and
  Facebook posts can contain phone numbers). Only structured
  fields go in.

## Development / tests

```powershell
cd worker
npm test          # node --test: embed/tag/diff unit tests
npx wrangler dev  # local dev server
npx wrangler tail # live logs while testing
```

## Troubleshooting

- **Save banner says "could not be sent"** — check `wrangler tail`,
  confirm the channel ID secret points at a forum channel the bot
  can see, and that the bot has the five permissions above.
- **Post created but no tags** — tag names in Discord must match
  the table in step 2 exactly (including `Layout ?`).
- **Update check returns `401`** — `FORUM_PROXY_SECRET` in the
  caller must equal the `PROXY_SECRET` Worker secret.
- **Check "ok" but `updated: 0` when you expected a change** — the
  Worker reads `listings.json` from GitHub `main`, so local-only
  changes are invisible until they are committed and pushed.
