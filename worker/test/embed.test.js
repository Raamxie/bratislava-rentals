import assert from "node:assert/strict";
import { test } from "node:test";
import { buildContent, buildEmbed, buildForumPost, formatEur } from "../src/embed.js";

const listing = {
  id: "abc123", source: "nehnutelnosti", title: "2+1 Ružinov, furnished",
  url: "https://www.nehnutelnosti.sk/en/a/abc123", price: 850, total_price: 1050, services: 200,
  area: 55, rooms: 3, layout_raw: "2+1", layout_class: "primary", district: "Ružinov",
  furnished: true, available_immediately: true, image_url: "https://example.com/photo.jpg",
  category: "flat", balcony: true, elevator: true, parking: false, score: 42,
  reasons: ["Good price", "Primary layout"], first_seen: "2026-12-30T00:00:00+00:00",
};

test("formatEur keeps integers plain and trims trailing zeros", () => {
  assert.equal(formatEur(850), "€850");
  assert.equal(formatEur(850.5), "€850.5");
  assert.equal(formatEur(850.55), "€850.55");
  assert.equal(formatEur(null), "?");
});

test("embed carries link, image, and price fields", () => {
  const embed = buildEmbed(listing);
  assert.equal(embed.url, listing.url);
  assert.deepEqual(embed.image, { url: listing.image_url });
  const names = embed.fields.map((f) => f.name);
  assert.ok(names.includes("Price") && names.includes("All-in") && names.includes("Utilities"));
  assert.ok(embed.fields.length <= 25);
  assert.ok(embed.fields.every((f) => f.value.length <= 1024));
});

test("embed handles unknown price, availability, and furnished", () => {
  const bare = { id: "x", source: "bazos", title: "Flat", url: "https://example.com" };
  const embed = buildEmbed(bare);
  assert.equal(embed.fields[0].value, "?");
  assert.equal(embed.fields.find((f) => f.name === "Available").value, "Availability unknown");
  assert.equal(embed.fields.find((f) => f.name === "Furnished").value, "Furnished ?");
  assert.equal("image" in embed, false);
});

test("content includes price, availability, amenities, and link within 2000 chars", () => {
  const content = buildContent(listing);
  assert.ok(content.length <= 2000);
  assert.match(content, /€850\/mo/);
  assert.match(content, /All-in: €1050/);
  assert.match(content, /Available now/);
  assert.match(content, /Balcony/);
  assert.ok(content.endsWith(listing.url));
});

test("thread name is truncated to 100 chars", () => {
  const post = buildForumPost({ ...listing, title: "x".repeat(300) });
  assert.equal(post.name.length, 100);
});
