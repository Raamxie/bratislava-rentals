// Cloudflare Worker: bridge between the static dashboard and a Discord bot.
//
//   POST /favourite            {source, id}  -> create a forum post (deduped)
//   POST /internal/check-updates             -> follow-up messages for changes
//
// The bot token and forum channel ID are Worker secrets; the KV binding
// FORUM_KV holds one record per posted listing. See README.md.

import { buildForumPost } from "./embed.js";
import { desiredTagNames, resolveTagIds } from "./tags.js";
import { buildBackMessage, buildDeadMessage, buildUpdateMessage, diffChanges, snapshotOf } from "./diff.js";
import { createForumPost, fetchListings, getChannel, postThreadMessage } from "./discord.js";
import { getRecord, kvKey, listRecords, putRecord } from "./store.js";
import { dispatchScrape } from "./trigger.js";

const UPDATE_COOLDOWN_MS = 60 * 60 * 1000; // at most one update per listing per hour

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin");
  if (!origin) return {};
  const allowed = (env.ALLOWED_ORIGINS || "").split(",").map((s) => s.trim()).filter(Boolean);
  if (!allowed.includes(origin)) return {};
  return {
    "Access-Control-Allow-Origin": origin,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, X-Proxy-Secret",
    "Access-Control-Max-Age": "86400",
  };
}

function jsonResponse(body, status, headers) {
  return Response.json(body, { status, headers: { ...headers, "Content-Type": "application/json" } });
}

function secretsEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function handleFavourite(request, env, headers) {
  let payload;
  try {
    payload = await request.json();
  } catch {
    return jsonResponse({ ok: false, error: "Invalid JSON body" }, 400, headers);
  }
  const source = typeof payload?.source === "string" ? payload.source.trim() : "";
  const id = typeof payload?.id === "string" ? payload.id.trim() : "";
  if (!source || !id || source.length > 128 || id.length > 128 || /[\s\x00-\x1f]/.test(source + id)) {
    return jsonResponse({ ok: false, error: "source and id are required" }, 400, headers);
  }

  const listings = await fetchListings(env, { cacheTtl: 300 });
  const listing = listings.find((item) => item.source === source && item.id === id);
  if (!listing) return jsonResponse({ ok: false, error: "Listing not found" }, 404, headers);

  const key = kvKey(source, id);
  const existing = await getRecord(env, key);
  if (existing?.thread_id) {
    return jsonResponse(
      { ok: true, duplicate: true, thread_id: existing.thread_id, thread_url: threadUrl(existing) },
      200,
      headers,
    );
  }

  const { name, content, embed } = buildForumPost(listing);
  const channel = await getChannel(env, env.DISCORD_FORUM_CHANNEL_ID);
  const tagIds = resolveTagIds(channel.available_tags, desiredTagNames(listing));
  const created = await createForumPost(env, { name, content, embed, tagIds });
  const record = {
    source,
    id,
    thread_id: created.thread_id,
    message_id: created.message_id,
    guild_id: created.guild_id || channel.guild_id,
    created_at: new Date().toISOString(),
    snapshot: snapshotOf(listing),
    last_update_at: null,
    dead_notified: false,
  };
  await putRecord(env, key, record);
  return jsonResponse({ ok: true, duplicate: false, thread_id: created.thread_id, thread_url: threadUrl(record) }, 201, headers);
}

function threadUrl(record) {
  return record.guild_id ? `https://discord.com/channels/${record.guild_id}/${record.thread_id}` : null;
}

async function handleCheckUpdates(request, env, headers) {
  if (!secretsEqual(request.headers.get("X-Proxy-Secret") || "", env.PROXY_SECRET || "")) {
    return jsonResponse({ ok: false, error: "Unauthorized" }, 401, headers);
  }
  const listings = await fetchListings(env);
  const byKey = new Map(listings.map((item) => [`${item.source}:${item.id}`, item]));
  const records = await listRecords(env);
  const now = Date.now();
  let checked = 0, updated = 0, dead = 0, skipped = 0;

  for (const record of records) {
    checked += 1;
    const current = byKey.get(`${record.source}:${record.id}`);
    const key = kvKey(record.source, record.id);
    if (!current) {
      if (!record.dead_notified) {
        await postThreadMessage(env, record.thread_id, buildDeadMessage(record.snapshot?.title));
        record.dead_notified = true;
        record.last_update_at = new Date(now).toISOString();
        await putRecord(env, key, record);
        dead += 1;
      }
      continue;
    }
    if (record.dead_notified) {
      await postThreadMessage(env, record.thread_id, buildBackMessage(current.title, current.url));
      record.dead_notified = false;
      record.snapshot = snapshotOf(current);
      record.last_update_at = new Date(now).toISOString();
      await putRecord(env, key, record);
      updated += 1;
      continue;
    }
    const changes = diffChanges(record.snapshot, current);
    if (!changes.length) continue;
    const last = record.last_update_at ? Date.parse(record.last_update_at) : 0;
    if (now - last < UPDATE_COOLDOWN_MS) {
      skipped += 1;
      continue;
    }
    await postThreadMessage(env, record.thread_id, buildUpdateMessage(current.title, changes, current.url));
    record.snapshot = snapshotOf(current);
    record.last_update_at = new Date(now).toISOString();
    await putRecord(env, key, record);
    updated += 1;
  }
  return jsonResponse({ ok: true, checked, updated, dead, skipped_cooldown: skipped }, 200, headers);
}

export default {
  // Cron trigger (see [triggers] in wrangler.toml): re-trigger the scrape
  // workflow every 5 minutes. GitHub's own schedule is best-effort and
  // silently drops runs; dispatching explicitly is reliable. No-ops until
  // the GITHUB_DISPATCH_TOKEN secret is set.
  async scheduled(_event, env) {
    try {
      const result = await dispatchScrape(env);
      if (!result.ok) console.error("Scrape dispatch failed", result);
    } catch (error) {
      console.error("Scrape dispatch failed", error);
    }
  },

  async fetch(request, env) {
    const headers = corsHeaders(request, env);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers });
    const url = new URL(request.url);
    try {
      if (request.method === "POST" && url.pathname === "/favourite") return await handleFavourite(request, env, headers);
      if (request.method === "POST" && url.pathname === "/internal/check-updates") return await handleCheckUpdates(request, env, headers);
      return jsonResponse({ ok: false, error: "Not found" }, 404, headers);
    } catch (error) {
      console.error(error);
      return jsonResponse({ ok: false, error: "Internal error" }, 500, headers);
    }
  },
};
