"""One-off capture of a single Facebook Marketplace item's raw JSON.

Usage:
    .venv\\Scripts\\python scripts\\fb_capture_item.py 4304683253089888

Opens a headed Chromium window with the persistent local profile
(data/fb_profile/, gitignored). Log in manually if prompted; the script
never stores credentials and stops on a checkpoint. It loads the item
page, captures every /api/graphql/ response body and the page's embedded
application/json scripts, dumps them to a gitignored
data/fb_debug_item_<id>.json file, then prints the location subtree of
every JSON node whose id matches the requested item, plus every string
hit for Trnava / Clementisa / Vladimira.

Read-only: no joins, likes, or comments. This does not touch
data/listings.json or the dashboard.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.facebook_collector import (  # noqa: E402
    FacebookLoginError,
    _decline_cookies,
    _is_login_page,
    wait_for_login,
)

DEFAULT_PROFILE_DIR = PROJECT_ROOT / "data" / "fb_profile"
_NEEDLES = ("trnava", "clementisa", "vladim")


# ---------------------------------------------------------------------------
# Pure helpers (unit tested offline)
# ---------------------------------------------------------------------------


def parse_json_bodies(bodies: list[str]) -> list[object]:
    """Parse NDJSON response bodies into JSON objects (skip bad lines)."""

    objects: list[object] = []
    for body in bodies:
        for line in (body or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                objects.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return objects


def parse_embedded_json_objects(html: str) -> list[object]:
    """Parse application/json scripts from a page's HTML."""

    from bs4 import BeautifulSoup

    objects: list[object] = []
    soup = BeautifulSoup(html or "", "html.parser")
    for script in soup.select("script[type='application/json']"):
        try:
            objects.append(json.loads(script.string or ""))
        except (json.JSONDecodeError, TypeError):
            continue
    return objects


def find_nodes_by_id(node: object, target_id: str) -> list[dict]:
    """Every dict in ``node`` whose ``id`` (str or int) equals target_id."""

    found: list[dict] = []
    if isinstance(node, dict):
        if str(node.get("id")) == str(target_id):
            found.append(node)
        for value in node.values():
            found.extend(find_nodes_by_id(value, target_id))
    elif isinstance(node, list):
        for item in node:
            found.extend(find_nodes_by_id(item, target_id))
    return found


def find_string_matches(
    node: object, needles: tuple[str, ...] = _NEEDLES, path: str = "$"
) -> list[tuple[str, str]]:
    """(path, value) for every string containing any needle (case-insensitive)."""

    hits: list[tuple[str, str]] = []
    if isinstance(node, str):
        lowered = node.lower()
        if any(needle.lower() in lowered for needle in needles):
            hits.append((path, node))
    elif isinstance(node, dict):
        for key, value in node.items():
            hits.extend(find_string_matches(value, needles, f"{path}.{key}"))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            hits.extend(find_string_matches(item, needles, f"{path}[{index}]"))
    return hits


def analyse(item_id: str, objects: list[object]) -> int:
    """Print nodes matching item_id and needle hits. Returns node count."""

    nodes = []
    for obj in objects:
        nodes.extend(find_nodes_by_id(obj, item_id))
    print(f"\n=== nodes with id == {item_id}: {len(nodes)} ===")
    for index, node in enumerate(nodes):
        print(f"\n--- node {index}: keys = {sorted(node)}")
        print(f"    title: {node.get('marketplace_listing_title')!r}")
        print(f"    price: {node.get('listing_price')!r}")
        location = node.get("location")
        print(f"    location: {json.dumps(location, ensure_ascii=False, indent=2)}")
        other = {
            key: value
            for key, value in node.items()
            if key not in {"location", "marketplace_listing_title", "listing_price"}
            and isinstance(value, (str, int, float, bool))
        }
        if other:
            print(f"    other scalar fields: {other}")

    hits = []
    for obj in objects:
        hits.extend(find_string_matches(obj))
    print(f"\n=== string hits for {_NEEDLES}: {len(hits)} ===")
    for path, value in hits[:40]:
        print(f"    {path}: {value[:200]!r}")
    if len(hits) > 40:
        print(f"    ... and {len(hits) - 40} more (see dump file)")
    return len(nodes)


# ---------------------------------------------------------------------------
# Browser driver (headed, manual login, persistent profile)
# ---------------------------------------------------------------------------


def capture_item(
    item_id: str,
    *,
    profile_dir: str | Path = DEFAULT_PROFILE_DIR,
    headless: bool = False,
    login_timeout: int = 300,
) -> dict:
    """Load one Marketplace item page and capture its raw JSON."""

    from playwright.sync_api import sync_playwright

    url = f"https://www.facebook.com/marketplace/item/{item_id}/"
    captured: list[dict] = []

    def on_response(response) -> None:
        if "/api/graphql/" not in response.url:
            return
        try:
            captured.append(
                {
                    "kind": "graphql",
                    "url": response.url,
                    "body": response.body().decode("utf-8", "replace"),
                }
            )
        except Exception:
            pass

    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(profile_dir), headless=headless,
            viewport={"width": 1400, "height": 900}, locale="en-US",
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.on("response", on_response)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                time.sleep(5)
                _decline_cookies(page)
                if _is_login_page(page):
                    wait_for_login(page, timeout=login_timeout)
                    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                    time.sleep(5)
                    _decline_cookies(page)
                if _is_login_page(page):
                    raise FacebookLoginError("Login wall on item page — stopping.")
                for _ in range(3):
                    time.sleep(1.5)
                    page.evaluate("window.scrollBy(0, 900)")
                    time.sleep(1.5)
                captured.append(
                    {"kind": "embedded", "url": str(page.url), "body": page.content()}
                )
            finally:
                try:
                    page.remove_listener("response", on_response)
                except Exception:
                    pass
        finally:
            context.close()

    return {
        "item_id": item_id,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "captured": captured,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture raw JSON for one Marketplace item.")
    parser.add_argument("item_id", help="Marketplace item id, e.g. 4304683253089888.")
    parser.add_argument("--out", default="",
                        help="Dump path (default: data/fb_debug_item_<id>.json).")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--login-timeout", type=int, default=300)
    args = parser.parse_args()

    try:
        dump = capture_item(
            args.item_id, headless=args.headless, login_timeout=args.login_timeout
        )
    except FacebookLoginError as exc:
        print(f"Login failed: {exc}", file=sys.stderr)
        return 3

    out_path = Path(args.out) if args.out else (
        PROJECT_ROOT / "data" / f"fb_debug_item_{args.item_id}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(dump, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"dumped {len(dump['captured'])} captures -> {out_path}")

    objects = parse_json_bodies(
        [entry["body"] for entry in dump["captured"] if entry["kind"] == "graphql"]
    )
    for entry in dump["captured"]:
        if entry["kind"] == "embedded":
            objects.extend(parse_embedded_json_objects(entry["body"]))
    print(f"parsed {len(objects)} JSON objects")
    return 0 if analyse(args.item_id, objects) else 1


if __name__ == "__main__":
    raise SystemExit(main())
