"""Audit joined groups: member count, privacy, recent-post sample.

Reads data/fb_joined_groups.json, visits each group once with the
saved profile, writes data/fb_group_audit.json. Read-only.
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = PROJECT_ROOT / "data" / "fb_profile"
IN_PATH = PROJECT_ROOT / "data" / "fb_joined_groups.json"
OUT_PATH = PROJECT_ROOT / "data" / "fb_group_audit.json"

from playwright.sync_api import sync_playwright

def _decline_cookies(page) -> None:
    try:
        btn = page.get_by_role("button", name="Decline optional cookies")
        if btn.count() > 0 and btn.first.is_visible(timeout=2_000):
            btn.first.click()
            time.sleep(1)
    except Exception:
        pass

joined = json.loads(IN_PATH.read_text(encoding="utf-8"))["groups"]
audit = []
with sync_playwright() as pw:
    context = pw.chromium.launch_persistent_context(
        str(PROFILE_DIR), headless=False,
        viewport={"width": 1400, "height": 900}, locale="en-US",
    )
    page = context.pages[0] if context.pages else context.new_page()
    for group in joined:
        page.goto(group["url"], wait_until="domcontentloaded", timeout=60_000)
        time.sleep(6)
        _decline_cookies(page)
        time.sleep(2)
        text = page.inner_text("body")[:6000]
        member_match = re.search(r"([\d.,]+\s*(?:K|tis\.|thousand)?\s*member[s]?)", text, re.I)
        privacy = "Public" if "Public" in text[:2000] else ("Private" if "Private" in text[:2000] else "unknown")
        audit.append({
            "name": group["name"],
            "url": group["url"],
            "title": page.title(),
            "member_count_text": member_match.group(1) if member_match else None,
            "privacy_hint": privacy,
            "body_head": text[:3000],
        })
        print(f"- {group['name']}: {audit[-1]['member_count_text']} | {privacy}")
        time.sleep(3)
    context.close()

OUT_PATH.write_text(json.dumps(
    {"audited_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
     "groups": audit}, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Wrote {OUT_PATH} ({len(audit)} groups)")
