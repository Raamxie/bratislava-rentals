import assert from "node:assert/strict";
import { test } from "node:test";
import { desiredTagNames, resolveTagIds } from "../src/tags.js";

test("tag priority: district, layout, availability, furnished, source, capped at 5", () => {
  const names = desiredTagNames({
    district: "Ružinov", layout_class: "primary", available_immediately: true,
    furnished: true, source: "nehnutelnosti",
  });
  assert.deepEqual(names, ["Ružinov", "Primary", "Available now", "Furnished", "nehnutelnosti"]);
});

test("facebook sources map to the single facebook tag", () => {
  assert.deepEqual(desiredTagNames({ source: "facebook_marketplace" }), ["facebook"]);
  assert.deepEqual(desiredTagNames({ source: "facebook_group" }), ["facebook"]);
});

test("unknown layout and unknown furnished produce no such tags", () => {
  assert.deepEqual(desiredTagNames({ layout_class: "unknown", furnished: null, source: "bazos" }), ["Layout ?", "bazos"]);
});

test("resolveTagIds keeps priority order and skips missing tags", () => {
  const available = [{ name: "bazos", id: "1" }, { name: "Ružinov", id: "2" }];
  assert.deepEqual(resolveTagIds(available, ["Ružinov", "Primary", "bazos"]), ["2", "1"]);
  assert.deepEqual(resolveTagIds([], ["Ružinov"]), []);
});
