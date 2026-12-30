import assert from "node:assert/strict";
import { test } from "node:test";
import { buildBackMessage, buildDeadMessage, buildUpdateMessage, diffChanges, snapshotOf } from "../src/diff.js";

const before = {
  id: "1", source: "bazos", title: "2+1 flat", url: "https://example.com/1",
  price: 850, total_price: 1050, services: 200, area: 55, rooms: 3,
  layout_raw: "2+1", district: "Ružinov", furnished: true,
  available_from: null, available_immediately: true, image_url: null,
  category: "flat", verified: true,
};

test("snapshot captures the meaningful fields only", () => {
  const snap = snapshotOf({ ...before, score: 99, reasons: ["x"], description: "secret phone 0900" });
  assert.equal(snap.price, 850);
  assert.equal("score" in snap, false);
  assert.equal("description" in snap, false);
});

test("no changes when only score/reasons churn", () => {
  assert.deepEqual(diffChanges(snapshotOf(before), { ...before, score: 1, reasons: ["new"], is_new: true }), []);
});

test("price and availability changes are reported", () => {
  const changes = diffChanges(snapshotOf(before), { ...before, price: 800, available_immediately: false, available_from: "2027-02-01" });
  assert.ok(changes.includes("Price: €850 → €800"));
  assert.ok(changes.includes("Available: Available now → From 2027-02-01"));
});

test("dead link and photo transitions are reported", () => {
  assert.ok(diffChanges(snapshotOf(before), { ...before, verified: false }).includes("Link now verified dead"));
  assert.ok(diffChanges(snapshotOf(before), { ...before, image_url: "https://example.com/p.jpg" }).includes("Photo added"));
});

test("update message stays under 2000 chars and links the listing", () => {
  const msg = buildUpdateMessage("Flat", ["Price: €850 → €800"], "https://example.com/1");
  assert.ok(msg.length <= 2000);
  assert.match(msg, /Price: €850 → €800/);
  assert.match(msg, /\[View listing\]\(https:\/\/example\.com\/1\)/);
});

test("dead and back messages mention the title", () => {
  assert.match(buildDeadMessage("My flat"), /My flat/);
  assert.match(buildBackMessage("My flat", "https://example.com/1"), /live again/);
});
