// Update detection for saved listings: compare a stored snapshot (taken when
// the forum post was created / last updated) against the current record and
// describe only meaningful changes. Pure functions for unit testing.

import { availText, furnishedText, formatEur } from "./embed.js";

const SNAPSHOT_FIELDS = [
  "title", "url", "price", "total_price", "services", "area", "rooms",
  "layout_raw", "district", "furnished", "available_from",
  "available_immediately", "image_url", "category", "verified",
];

export function snapshotOf(listing) {
  const snapshot = {};
  for (const field of SNAPSHOT_FIELDS) snapshot[field] = listing[field] ?? null;
  return snapshot;
}

function numChange(label, prev, cur, format) {
  if (prev === cur) return null;
  if (prev == null && cur != null) return `${label} now stated: ${format(cur)}`;
  if (prev != null && cur == null) return `${label} no longer stated`;
  return `${label}: ${format(prev)} → ${format(cur)}`;
}

function textChange(label, prev, cur) {
  if (prev === cur) return null;
  if (prev == null && cur != null) return `${label} now: ${cur}`;
  if (prev != null && cur == null) return `${label} removed`;
  return `${label}: ${prev} → ${cur}`;
}

export function diffChanges(prev, current) {
  if (!prev) return [];
  const changes = [];
  const push = (c) => { if (c) changes.push(c); };

  push(textChange("Title", prev.title, current.title));
  push(numChange("Price", prev.price, current.price, formatEur));
  push(numChange("All-in", prev.total_price, current.total_price, formatEur));
  push(numChange("Utilities", prev.services, current.services, formatEur));
  push(numChange("Area", prev.area, current.area, (v) => `${Number(Number(v).toFixed(2)).toString()} m²`));
  push(numChange("Rooms", prev.rooms, current.rooms, String));
  push(textChange("Layout", prev.layout_raw, current.layout_raw));
  push(textChange("District", prev.district, current.district));
  push(textChange("Category", prev.category, current.category));
  if (prev.furnished !== current.furnished) {
    push(`Furnished: ${furnishedText(prev)} → ${furnishedText(current)}`);
  }
  if (prev.available_from !== current.available_from || prev.available_immediately !== current.available_immediately) {
    push(`Available: ${availText(prev)} → ${availText(current)}`);
  }
  if (prev.image_url !== current.image_url) {
    push(!prev.image_url && current.image_url ? "Photo added" : current.image_url ? "Photo updated" : "Photo removed");
  }
  if (prev.url !== current.url) push(`Link changed: ${current.url}`);
  if (prev.verified !== false && current.verified === false) push("Link now verified dead");
  else if (prev.verified === false && current.verified === true) push("Link verified live again");
  return changes;
}

export function buildUpdateMessage(title, changes, url) {
  const lines = [`📢 **Update — ${title || "Listing"}**`, ...changes.map((c) => `• ${c}`)];
  if (url) lines.push(`[View listing](${url})`);
  const text = lines.join("\n");
  return text.length > 2000 ? `${text.slice(0, 1999)}…` : text;
}

export function buildDeadMessage(title) {
  return `⚠️ **No longer in the feed — ${title || "Listing"}**\nIt was removed from the stored listings or its link verified dead. This post is kept for reference.`;
}

export function buildBackMessage(title, url) {
  return `✅ **Back in the feed — ${title || "Listing"}**\nIt is live again.${url ? ` [View listing](${url})` : ""}`;
}
