// External trigger for the scrape workflow.
//
// GitHub's own `schedule` event is best-effort: runs can be delayed by
// tens of minutes or dropped entirely (this repo saw zero scheduled runs
// for ~6 hours after moving to a 5-minute cron, while push and
// workflow_dispatch runs worked fine). A Worker cron calling
// workflow_dispatch fires reliably, so the Worker re-triggers the scrape
// every 5 minutes as a fallback; the workflow's concurrency group keeps
// any duplicate (schedule + dispatch) from overlapping.
//
// The GitHub token is a Worker secret (GITHUB_DISPATCH_TOKEN): a
// fine-grained PAT scoped to this repo with Actions: Read and write
// (GitHub's docs list this as sufficient; some setups also require
// Workflows: Read and write, which is harmless to grant as well).

const DEFAULT_REPO = "Raamxie/bratislava-rentals";
const DEFAULT_WORKFLOW = "scrape.yml";
const DEFAULT_REF = "main";

export async function dispatchScrape(env, fetchFn = fetch) {
  const token = env.GITHUB_DISPATCH_TOKEN;
  if (!token) {
    console.log("GITHUB_DISPATCH_TOKEN not set; skipping scrape dispatch");
    return { ok: false, skipped: true, reason: "GITHUB_DISPATCH_TOKEN not set" };
  }
  const repo = env.GITHUB_REPO || DEFAULT_REPO;
  const workflow = env.SCRAPE_WORKFLOW || DEFAULT_WORKFLOW;
  const ref = env.DISPATCH_REF || DEFAULT_REF;
  const response = await fetchFn(
    `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        // GitHub's API rejects requests without a User-Agent header with
        // a 403 ("Request forbidden by administrative rules").
        "User-Agent": "bratislava-rentals-scrape-trigger",
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref }),
    },
  );
  // A successful dispatch returns 204 No Content. On failure, surface
  // GitHub's error body and X-Accepted-GitHub-Permissions header so a
  // 403 says exactly which permission is missing instead of a bare code.
  const result = { ok: response.status === 204, status: response.status };
  if (!result.ok) {
    if (typeof response.text === "function") {
      result.body = (await response.text()).slice(0, 500);
    }
    if (response.headers && typeof response.headers.get === "function") {
      const accepted = response.headers.get("x-accepted-github-permissions");
      if (accepted) result.acceptedPermissions = accepted;
    }
  }
  return result;
}
