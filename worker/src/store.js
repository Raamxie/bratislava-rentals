// Workers KV state: one record per posted listing, keyed by source:id.
// Record shape:
//   { source, id, thread_id, message_id, guild_id, created_at,
//     snapshot, last_update_at, dead_notified }

export function kvKey(source, id) {
  return `forum:${source}:${id}`;
}

export async function getRecord(env, key) {
  const raw = await env.FORUM_KV.get(key);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export async function putRecord(env, key, record) {
  await env.FORUM_KV.put(key, JSON.stringify(record));
}

export async function listRecords(env) {
  const records = [];
  let cursor;
  do {
    const page = await env.FORUM_KV.list({ prefix: "forum:", cursor });
    for (const item of page.keys) {
      const record = await getRecord(env, item.name);
      if (record) records.push(record);
    }
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return records;
}
