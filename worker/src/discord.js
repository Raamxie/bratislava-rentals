// Discord REST API client (bot token). No discord.js library needed — the
// forum-post and thread-message endpoints are plain HTTP.

const API_BASE = "https://discord.com/api/v10";
const DEFAULT_LISTINGS_URL =
  "https://raw.githubusercontent.com/raamxie/bratislava-rentals/main/data/listings.json";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function discordRequest(env, method, path, body, { retry429 = true } = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    method,
    headers: {
      Authorization: `Bot ${env.DISCORD_BOT_TOKEN}`,
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 429 && retry429) {
    let retryAfter = 1;
    try {
      retryAfter = Number((await response.clone().json()).retry_after) || 1;
    } catch {
      // fall through with the default delay
    }
    await sleep(Math.min(retryAfter * 1000, 5000));
    return discordRequest(env, method, path, body, { retry429: false });
  }
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(`Discord ${method} ${path} failed (${response.status}): ${text.slice(0, 300)}`);
  }
  return response.status === 204 ? null : response.json();
}

export async function getChannel(env, channelId) {
  const data = await discordRequest(env, "GET", `/channels/${channelId}`);
  return { guild_id: data.guild_id, available_tags: data.available_tags || [] };
}

export async function createForumPost(env, { name, content, embed, tagIds }) {
  const data = await discordRequest(env, "POST", `/channels/${env.DISCORD_FORUM_CHANNEL_ID}/threads`, {
    name,
    type: 12, // GUILD_FORUM_POST
    auto_archive_duration: 10080, // 7 days
    message: { content, embeds: [embed] },
    applied_tags: tagIds,
  });
  return {
    thread_id: data.id,
    message_id: data.message ? data.message.id : null,
    guild_id: data.guild_id,
  };
}

export async function postThreadMessage(env, threadId, content) {
  return discordRequest(env, "POST", `/channels/${threadId}/messages`, { content });
}

// cacheTtl (seconds) is only used by the save path; check-updates always
// fetches fresh so it sees the just-committed listings.json.
export async function fetchListings(env, { cacheTtl } = {}) {
  const url = env.LISTINGS_URL || DEFAULT_LISTINGS_URL;
  const init = cacheTtl ? { cf: { cacheTtl } } : {};
  const response = await fetch(url, init);
  if (!response.ok) throw new Error(`Failed to fetch listings (${response.status})`);
  const data = await response.json();
  if (!Array.isArray(data.listings)) throw new Error("Listings payload has no listings array");
  return data.listings;
}
