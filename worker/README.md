# Discord forum Worker

Bridges the (static) dashboard to a Discord **bot** so saving a listing
creates a forum post. Webhooks cannot create forum threads, so this uses
the bot REST API directly — no `discord.py`, no always-on server.

Endpoints:

| Endpoint | Who calls it | What it does |
| --- | --- | --- |
| `POST /favourite` `{source, id}` | Dashboard Save buttons | Creates a forum post (deduped by `source:id` in KV) with title, link, image, price/layout/availability fields, and forum tags resolved by name. |
| `POST /internal/check-updates` | GitHub Actions after each scrape (and local `fb_collect`) | Diffs saved listings against their stored snapshots and posts a follow-up message for meaningful changes (price, availability, dead links, …). |

State lives in Workers KV (`FORUM_KV`): one record per posted listing
with `thread_id`, `guild_id`, a field snapshot, and `last_update_at`.
Unsaving never touches Discord.

## Setup (free tier, no card)

1. `npx wrangler login` (browser OAuth).
2. Create the KV namespace and paste the printed id into `wrangler.toml`
   (`REPLACE_WITH_KV_NAMESPACE_ID`):
   ```powershell
   npx wrangler kv namespace create FORUM_KV
   ```
3. Set secrets (prompts locally; never commit them):
   ```powershell
   npx wrangler secret put DISCORD_BOT_TOKEN
   npx wrangler secret put DISCORD_FORUM_CHANNEL_ID
   npx wrangler secret put PROXY_SECRET
   ```
   `PROXY_SECRET` must also be set as the `FORUM_PROXY_SECRET` GitHub
   Actions secret; `FORUM_PROXY_URL` (the `*.workers.dev` URL printed by
   deploy) is set as a GitHub Actions secret and as the public
   `FORUM_PROXY_URL` env var used to build the static dashboard.
4. `npx wrangler deploy` — then test a save in the test forum channel.

The bot needs: View Channel, Send Messages in Threads, Create Public
Threads, Embed Links, Read Message History. Forum tags are resolved by
name from the channel's live `available_tags`, so a channel missing some
tags still works (those tags are simply skipped); add tags later and
they start applying automatically.

## Notes / limits

- Workers Free: 100k requests/day, 100k KV reads/day, 1k KV writes/day,
  10 ms CPU per invocation. This use (a few saves + 6 update checks/day)
  is far below that. If the CPU cap ever bites as `listings.json` grows,
  the paid plan ($5/mo) removes it.
- `/favourite` has no authentication (the browser can't hold a secret);
  it only creates posts for listing keys that actually exist in
  `data/listings.json`, and KV dedup prevents repeat posts.
- The raw `description` is intentionally not posted (long, and Facebook
  posts can contain phone numbers). Only structured fields go in.
- `node --test` runs the embed/tag/diff unit tests.
