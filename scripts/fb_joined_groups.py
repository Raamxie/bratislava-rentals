"""List every Facebook group the logged-in account has joined.

Usage (headed, manual login once):

    .venv\\Scripts\\python scripts\\fb_joined_groups.py

Opens a headed Chromium window with a persistent local profile
(data/fb_profile/, gitignored). Log in yourself in that window
(password / 2FA never passes through this script). Once the login
form is gone, the script scrolls facebook.com/groups/joins/,
collects every /groups/<id-or-slug> link, and writes
data/fb_joined_groups.json (gitignored).

The persistent profile means later runs should already be logged in.
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = PROJECT_ROOT / "data" / "fb_profile"
OUT_PATH = PROJECT_ROOT / "data" / "fb_joined_groups.json"
JOINS_URL = "https://www.facebook.com/groups/joins/"

# Paths that look like /groups/<x> but are not a group.
NON_GROUP_SEGMENTS = {
    "joins", "joined", "feed", "discover", "create", "your-groups",
    "notifications", "settings", "search", "requests", "suggested",
    "announcements", "home",
}

EXTRACT_JS = """
() => {
  const seen = new Map();
  for (const a of document.querySelectorAll('a[href*="/groups/"]')) {
    const raw = a.getAttribute('href') || '';
    const match = raw.match(/\\/groups\\/([^/?#]+)/);
    if (!match) continue;
    const segment = match[1];
    if (segment === 'posts' || segment.length < 2) continue;
    const url = 'https://www.facebook.com/groups/' + segment + '/';
    if (seen.has(url)) continue;
    const text = (a.getAttribute('aria-label') || a.innerText || '').trim();
    if (!text) continue;
    const firstLine = text.split('\\n').map(s => s.trim()).filter(Boolean)[0] || '';
    if (!firstLine || firstLine.length < 2) continue;
    if (firstLine === 'View group' || firstLine.startsWith('Unread')) continue;
    seen.set(url, { name: firstLine, url, raw_text: text.replace(/\\s+/g, ' ').slice(0, 200) });
  }
  return [...seen.values()];
}
"""


def _is_login_page(page) -> bool:
    if "/login" in page.url or "checkpoint" in page.url:
        return True
    try:
        # Any password field in the DOM means logged out (the cookie
        # dialog can hide it visually, so don't rely on :visible).
        return page.locator('input[name="pass"]').count() > 0
    except Exception:
        return False


def _decline_cookies(page) -> None:
    """Dismiss the cookie-consent dialog so the login form is usable."""
    try:
        button = page.get_by_role("button", name="Decline optional cookies")
        if button.count() > 0 and button.first.is_visible(timeout=2_000):
            button.first.click()
            time.sleep(1)
    except Exception:
        pass


def _collect(page) -> list[dict]:
    collected: dict[str, dict] = {}
    stagnant = 0
    for _ in range(60):
        for item in page.evaluate(EXTRACT_JS):
            collected.setdefault(item["url"], item)
        before = len(collected)
        page.evaluate("window.scrollBy(0, document.documentElement.scrollHeight)")
        time.sleep(1.2)
        page.evaluate("window.scrollBy(0, document.documentElement.scrollHeight)")
        time.sleep(1.2)
        if len(collected) == before:
            stagnant += 1
            if stagnant >= 4:
                break
        else:
            stagnant = 0
    # Drop non-group routes Facebook links to from the joins page.
    return [
        item for item in collected.values()
        if item["url"].rsplit("/", 2)[-2] not in NON_GROUP_SEGMENTS
        and not re.search(r"/(posts|announcements|media|events)/", item["url"])
    ]


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is not installed. Run:", file=sys.stderr)
        print("  .venv\\Scripts\\python -m pip install playwright", file=sys.stderr)
        print("  .venv\\Scripts\\python -m playwright install chromium", file=sys.stderr)
        return 2

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1400, "height": 900},
            locale="en-US",
        )
        page = context.pages[0] if context.pages else context.new_page()
        print(f"Opening {JOINS_URL} ...")
        print("If a login form appears, log in in the browser window yourself.")
        print("Waiting up to 5 minutes for login to complete ...")
        page.goto(JOINS_URL, wait_until="domcontentloaded", timeout=60_000)
        time.sleep(5)
        _decline_cookies(page)

        deadline = time.time() + 300
        logged_out_checks = 0
        while time.time() < deadline:
            if not _is_login_page(page):
                logged_out_checks += 1
                if logged_out_checks >= 2:
                    break
            else:
                logged_out_checks = 0
                _decline_cookies(page)
            time.sleep(3)
        else:
            print("Timed out waiting for login.", file=sys.stderr)
            context.close()
            return 3
        # Login may have landed on the feed; go to the joins list for real.
        page.goto(JOINS_URL, wait_until="domcontentloaded", timeout=60_000)
        time.sleep(5)
        _decline_cookies(page)
        time.sleep(3)

        groups = _collect(page)
        context.close()

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(
            {
                "collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "count": len(groups),
                "groups": groups,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nFound {len(groups)} joined groups -> {OUT_PATH}")
    for item in groups:
        print(f"- {item['name']}  {item['url']}")
    return 0 if groups else 4


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
