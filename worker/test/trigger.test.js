import assert from "node:assert/strict";
import { test } from "node:test";
import { dispatchScrape } from "../src/trigger.js";

test("skips dispatch (without calling fetch) when no token is set", async () => {
  let called = false;
  const result = await dispatchScrape({}, async () => {
    called = true;
    return { status: 204 };
  });
  assert.equal(called, false);
  assert.equal(result.ok, false);
  assert.equal(result.skipped, true);
});

test("dispatches workflow_dispatch to the configured workflow", async () => {
  let seen;
  const result = await dispatchScrape(
    { GITHUB_DISPATCH_TOKEN: "secret-token", GITHUB_REPO: "owner/repo", SCRAPE_WORKFLOW: "scrape.yml", DISPATCH_REF: "main" },
    async (url, options) => {
      seen = { url, options };
      return { status: 204 };
    },
  );
  assert.equal(result.ok, true);
  assert.equal(seen.url, "https://api.github.com/repos/owner/repo/actions/workflows/scrape.yml/dispatches");
  assert.equal(seen.options.method, "POST");
  assert.equal(seen.options.headers.Authorization, "Bearer secret-token");
  assert.deepEqual(JSON.parse(seen.options.body), { ref: "main" });
});

test("reports failure on a non-204 response", async () => {
  const result = await dispatchScrape({ GITHUB_DISPATCH_TOKEN: "x" }, async () => ({ status: 401 }));
  assert.equal(result.ok, false);
  assert.equal(result.status, 401);
});
