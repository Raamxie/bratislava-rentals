"""Local, logged-in Facebook group collector.

Why this exists: Meta removed the Groups API and Marketplace has no
public search API, so the only free automated route is a headed browser
driven by the user, logged into their own secondary account, on their
own machine. This module therefore:

- uses a persistent Playwright profile (``data/fb_profile/``) so the
  user logs in once, manually, in the headed window;
- never stores credentials — it only waits for the password field to
  disappear;
- stops immediately on a checkpoint / login wall instead of trying to
  solve anything;
- harvests post text from the JSON the page itself loads (embedded
  ``application/json`` scripts on first load, ``/api/graphql/`` response
  bodies while scrolling — Facebook virtualizes the feed DOM, so
  scrolled-past posts vanish from the DOM but their JSON is captured);
- drops seller names entirely and scrubs phone numbers from the text;
- feeds results through the same extract / filters / scoring / store
  path as the other sources. Collected posts are *not* live-verified
  (``verified`` stays ``None`` — the detail-page verifier skips
  ``facebook*`` sources), so they never get a "Dead link" badge.

Run it manually, about once a day: ``py scripts/fb_collect.py``.
It must never run on GitHub Actions (no login there, and automating
Facebook from CI is exactly the pattern that gets accounts locked).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import extract
from .extract import is_seeker_post  # re-exported: tests import it from here
from .config import AppConfig, load_config
from .dedupe import (
    dedupe_listings,
    drop_duplicates_against,
    prune_stored_duplicates,
)
from .forum_proxy import check_updates as forum_check_updates
from .filters import filter_listings, refilter_stored_listings
from .models import Listing
from .notify import notify_discord
from .scoring import score_all
from .store import (
    DEFAULT_LISTINGS_PATH,
    DEFAULT_STATE_PATH,
    load_listings,
    load_user_state,
    merge_listings,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE_DIR = PROJECT_ROOT / "data" / "fb_profile"

_POST_ID_RE = re.compile(r"/(?:posts|permalink)/(\d+)")
# Slovak numbers: 09xx xxx xxx (dashes allowed) and +421 xxx xxx xxx.
_PHONE_RE = re.compile(
    r"\b0\d{3}[\s.\-]?\d{3}[\s.\-]?\d{3}\b|\b\+?421[\s.\-]?\d{3}[\s.\-]?\d{3}[\s.\-]?\d{3}\b"
)
class FacebookLoginError(RuntimeError):
    """Login did not complete (or a checkpoint appeared) — abort."""


@dataclass
class RawPost:
    post_id: str
    url: str
    text: str
    posted_at: str | None = None
    group_url: str = ""
    image_urls: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Parsing (pure functions — unit tested offline against captured fixtures)
# ---------------------------------------------------------------------------

def _extract_post_id(node: dict) -> str | None:
    post_id = node.get("post_id")
    if isinstance(post_id, (str, int)) and str(post_id).isdigit():
        return str(post_id)
    for key in ("permalink_url", "wwwURL", "url"):
        value = node.get(key)
        if isinstance(value, str):
            match = _POST_ID_RE.search(value)
            if match:
                return match.group(1)
    return None


def _group_id_from_url(url: str) -> str | None:
    match = re.search(r"/groups/([^/?#]+)", url or "")
    return match.group(1) if match else None


def _chronological_group_url(group_url: str) -> str:
    """Group feed URL sorted by posting date, newest first.

    The plain group URL serves Facebook's default ``RECENT_ACTIVITY``
    ranking — posts surface by latest comment/reaction, so stale deals
    bumped by replies crowd out genuinely new ones during a fixed
    scroll budget. ``sorting_setting=CHRONOLOGICAL`` restores posting
    order (an existing value, e.g. RECENT_ACTIVITY, is replaced).
    """

    from urllib.parse import parse_qsl, urlsplit, urlunsplit

    parts = urlsplit(group_url)
    params = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "sorting_setting"
    ]
    params.append(("sorting_setting", "CHRONOLOGICAL"))
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, "&".join(
            f"{key}={value}" for key, value in params
        ), parts.fragment)
    )


def _canonical_url(post_id: str, group_url: str) -> str:
    group_id = _group_id_from_url(group_url)
    if group_id:
        return f"https://www.facebook.com/groups/{group_id}/posts/{post_id}/"
    return f"https://www.facebook.com/groups/posts/{post_id}/"


def _collect_timestamps(node: object, timestamps: dict[str, int]) -> None:
    """First pass: map post_id -> creation_time.

    ``creation_time`` lives on the feed-unit wrapper, which has no
    direct ``message`` (the text is nested under comet_sections), so
    message nodes alone never see it.
    """

    if isinstance(node, dict):
        post_id = node.get("post_id")
        creation_time = node.get("creation_time")
        if isinstance(post_id, (str, int)) and str(post_id).isdigit() and isinstance(
            creation_time, (int, float)
        ):
            timestamps.setdefault(str(post_id), int(creation_time))
        for value in node.values():
            _collect_timestamps(value, timestamps)
    elif isinstance(node, list):
        for item in node:
            _collect_timestamps(item, timestamps)


def _collect_image_uris(value: object, out: list[str]) -> None:
    """Collect ``image.uri`` strings from a photo-attachment subtree."""

    if isinstance(value, dict):
        image = value.get("image")
        if isinstance(image, dict) and isinstance(image.get("uri"), str) and image["uri"]:
            if image["uri"] not in out:
                out.append(image["uri"])
            return
        if isinstance(value.get("uri"), str) and value["uri"].startswith("https://"):
            typename = str(value.get("__typename") or "")
            if "Photo" in typename or "Image" in typename:
                if value["uri"] not in out:
                    out.append(value["uri"])
                return
        for item in value.values():
            _collect_image_uris(item, out)
    elif isinstance(value, list):
        for item in value:
            _collect_image_uris(item, out)


def _extract_attachment_image_urls(node: object) -> list[str]:
    """Photo URIs from every ``attachments`` subtree of a post node.

    Feed JSON carries photos as ``attachments`` (list or ``{"nodes": …}``)
    on the feed-unit / story node, with each photo under ``media.image``
    (or ``photo.image``). Scoped to ``attachments`` so actor profile
    pictures and other incidental images are never picked up.
    """

    found: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "attachments":
                    _collect_image_uris(item, found)
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(node)
    return found


def _add_candidate(
    found: dict[str, RawPost],
    node: dict,
    group_url: str,
    timestamps: dict[str, int],
) -> None:
    message = node.get("message")
    if not isinstance(message, dict):
        return
    text = message.get("text")
    if not isinstance(text, str) or len(text.strip()) < 40:
        return
    post_id = _extract_post_id(node)
    if not post_id:
        return  # highlight units / pinned rules have no numeric post id
    posted_at = None
    epoch = timestamps.get(post_id, node.get("creation_time"))
    if isinstance(epoch, (int, float)):
        try:
            posted_at = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(
                timespec="seconds"
            )
        except (OverflowError, OSError, ValueError):
            posted_at = None
    candidate = RawPost(
        post_id=post_id,
        url=_canonical_url(post_id, group_url),
        text=text.strip(),
        posted_at=posted_at,
        group_url=group_url,
        image_urls=_extract_attachment_image_urls(node),
    )
    existing = found.get(post_id)
    # The same story appears several times in a batch (top-level node
    # and nested message node); keep the longest capture. Prefer a
    # capture that carries a timestamp when lengths are close. Photos
    # are unioned: one capture may carry the attachments the other lacks.
    if existing is None or len(candidate.text) > len(existing.text) or (
        len(candidate.text) == len(existing.text)
        and candidate.posted_at
        and not existing.posted_at
    ):
        if existing is not None:
            candidate.image_urls += [
                url for url in existing.image_urls if url not in candidate.image_urls
            ]
        found[post_id] = candidate
    elif candidate.image_urls and not existing.image_urls:
        existing.image_urls = candidate.image_urls


def _walk(
    node: object,
    group_url: str,
    found: dict[str, RawPost],
    timestamps: dict[str, int],
    in_translation: bool = False,
) -> None:
    if isinstance(node, dict):
        if not in_translation:
            _add_candidate(found, node, group_url, timestamps)
        for key, value in node.items():
            _walk(value, group_url, found, timestamps, in_translation or key == "translation")
    elif isinstance(node, list):
        for item in node:
            _walk(item, group_url, found, timestamps, in_translation)


def _parse_objects(objects: list[object], group_url: str) -> list[RawPost]:
    timestamps: dict[str, int] = {}
    for obj in objects:
        _collect_timestamps(obj, timestamps)
    found: dict[str, RawPost] = {}
    for obj in objects:
        _walk(obj, group_url, found, timestamps)
    return list(found.values())


def parse_graphql_body(body: str, group_url: str = "") -> list[RawPost]:
    """Parse one ``/api/graphql/`` response body (NDJSON: one JSON
    object per line) into de-duplicated posts."""

    objects: list[object] = []
    for line in (body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            objects.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return _parse_objects(objects, group_url)


def parse_embedded_json(html: str, group_url: str = "") -> list[RawPost]:
    """Parse the ``application/json`` scripts of a group page's HTML.

    Covers the server-rendered first batch of posts, which never
    appears in a GraphQL response.
    """

    from bs4 import BeautifulSoup

    objects: list[object] = []
    soup = BeautifulSoup(html or "", "html.parser")
    for script in soup.select("script[type='application/json']"):
        try:
            objects.append(json.loads(script.string or ""))
        except (json.JSONDecodeError, TypeError):
            continue
    return _parse_objects(objects, group_url)


def merge_posts(*batches: list[RawPost]) -> list[RawPost]:
    """Merge post batches by post_id, keeping the longest text."""

    found: dict[str, RawPost] = {}
    for batch in batches:
        for post in batch:
            existing = found.get(post.post_id)
            if existing is None or len(post.text) > len(existing.text):
                if existing is not None:
                    post.image_urls += [
                        url for url in existing.image_urls if url not in post.image_urls
                    ]
                found[post.post_id] = post
            elif post.image_urls and not existing.image_urls:
                existing.image_urls = post.image_urls
    # Newest first, so downstream processing sees the latest deals
    # before older ones; posts without a timestamp go last.
    return sorted(
        found.values(),
        key=lambda post: post.posted_at or "",
        reverse=True,
    )


# Single-room detection lives in app.extract.is_single_room_offer so
# every source (groups, Marketplace, scrapers, paste-import) applies
# the same offer-language rules. Kept as a thin alias for callers that
# only have the post text.
def is_room_only_offer(text: str) -> bool:
    first_line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    return extract.is_single_room_offer(first_line, text or "")


def is_sale_post(text: str) -> bool:
    """True for sale-only posts ("na predaj") — not rentals."""

    return bool(re.search(r"\bna predaj\b|\bna prodej\b", text or "", re.IGNORECASE))


def _scrub(text: str) -> str:
    return _PHONE_RE.sub("[phone hidden]", text or "")


def post_to_listing(
    post: RawPost,
    *,
    group_name: str = "",
    max_price: float = 1000.0,
) -> Listing | None:
    """Turn a collected post into a Listing, or None if unusable."""

    text = (post.text or "").strip()
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if (
        len(text) < 10
        or is_seeker_post(text)
        or extract.is_single_room_offer(first_line, text)
        or is_sale_post(text)
    ):
        return None
    price = extract.detect_price_from_text(text, max_price=max_price)
    if price is None:
        return None  # no plausible rent -> not something we can rank
    title = ""
    for line in text.splitlines():
        if line.strip():
            title = line.strip()[:140]
            break
    if not title:
        title = "Facebook listing"
    if not re.search(r"\d\s*\+|\d-izb|2i|3i|garzónka|byt", title, re.IGNORECASE):
        title = f"[Facebook] {title}"

    layout_class, layout_raw = extract.classify_layout(title, text)
    available_from, immediately, unknown = extract.detect_availability(title, text)
    total_price, services = extract.detect_total_price(price, text)
    amenities = extract.detect_amenities(text)

    return Listing(
        id=post.post_id,
        source="facebook_group",
        title=_scrub(title),
        url=post.url,
        price=price,
        total_price=total_price,
        services=services,
        area=extract.detect_area(text),
        rooms=None,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=extract.detect_district(title, text),
        furnished=extract.detect_furnished(title, text),
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=post.image_urls[0] if post.image_urls else None,
        image_urls=list(post.image_urls),
        category=f"Facebook group: {group_name}" if group_name else "Facebook group",
        description=_scrub(text),
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=post.posted_at,
        verified=None,  # not live-verified; see module docstring
    )


# ---------------------------------------------------------------------------
# Browser driver (headed, manual login, persistent profile)
# ---------------------------------------------------------------------------

def _is_login_page(page) -> bool:
    if "/login" in page.url or "checkpoint" in page.url:
        return True
    try:
        # Any password field in the DOM means logged out (a cookie
        # dialog can hide it visually, so don't rely on :visible).
        return page.locator('input[name="pass"]').count() > 0
    except Exception:
        return False


def _decline_cookies(page) -> None:
    try:
        button = page.get_by_role("button", name="Decline optional cookies")
        if button.count() > 0 and button.first.is_visible(timeout=2_000):
            button.first.click()
            time.sleep(1)
    except Exception:
        pass


def wait_for_login(page, timeout: int = 300) -> None:
    """Wait until the password field is genuinely gone. Abort on
    checkpoint / timeout — never attempt to solve anything."""

    deadline = time.time() + timeout
    logged_out_checks = 0
    while time.time() < deadline:
        if "checkpoint" in page.url:
            raise FacebookLoginError("Checkpoint page detected — stopping.")
        if not _is_login_page(page):
            logged_out_checks += 1
            if logged_out_checks >= 2:
                return
        else:
            logged_out_checks = 0
            _decline_cookies(page)
        time.sleep(3)
    raise FacebookLoginError("Timed out waiting for login.")


def collect_group_posts(
    page,
    group_url: str,
    *,
    scroll_steps: int = 15,
    scroll_px: int = 900,
    delay: float = 1.5,
) -> list[RawPost]:
    """Scroll one group feed, harvesting posts from the JSON the page
    loads. Read-only: no joins, likes, or comments.

    Loads the feed in CHRONOLOGICAL (newest-posted-first) order, not
    Facebook's default recent-activity ranking."""

    captured_bodies: list[str] = []

    def on_response(response) -> None:
        if "/api/graphql/" not in response.url:
            return
        try:
            captured_bodies.append(response.body().decode("utf-8", "replace"))
        except Exception:
            pass

    page.on("response", on_response)
    try:
        page.goto(
            _chronological_group_url(group_url),
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        time.sleep(6)
        _decline_cookies(page)
        if _is_login_page(page):
            raise FacebookLoginError("Login wall on group page — stopping.")
        batches = [parse_embedded_json(page.content(), group_url)]
        prev_height = 0
        stagnant = 0
        for _ in range(max(1, scroll_steps)):
            time.sleep(delay)
            page.evaluate(f"window.scrollBy(0, {scroll_px})")
            time.sleep(delay)
            height = page.evaluate("document.documentElement.scrollHeight")
            if height == prev_height:
                stagnant += 1
                if stagnant >= 3:
                    break
            else:
                stagnant = 0
                prev_height = height
        for body in captured_bodies:
            batches.append(parse_graphql_body(body, group_url))
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    return merge_posts(*batches)


def select_candidates(
    fetched: list[Listing],
    config: AppConfig,
    listings_path: str | Path = DEFAULT_LISTINGS_PATH,
) -> tuple[list[Listing], dict, set[str]]:
    """Filter/dedupe freshly collected listings against the store.

    Mirrors the scraper pipeline, but in strict mode: Facebook post
    ids are per-group, so the same post cross-posted to another group
    (or a Marketplace re-listing) arrives as a *new* key in a later run
    and must be dropped against the stored copy — not just deduped
    within one batch. Strict mode keeps templated Marketplace titles
    (``1 spálňa 1 kúpeľňa Byt/obytný dom``) from collapsing unrelated
    flats that merely share a title and price. Also prunes stored
    duplicates, keeping the earliest copy.

    Returns (candidates, refiltered_existing_payload, prune_keys).
    """

    saved_ids = set(load_user_state(DEFAULT_STATE_PATH).get("saved", []))
    existing, pruned_keys = refilter_stored_listings(
        load_listings(listings_path), config.search, config.scoring, saved_ids
    )
    existing_listings: list[Listing] = []
    for raw in existing.get("listings", []):
        if isinstance(raw, dict):
            try:
                existing_listings.append(Listing.from_dict(raw))
            except (KeyError, TypeError):
                continue
    _, stored_duplicate_keys = prune_stored_duplicates(existing_listings, strict=True)
    candidates = drop_duplicates_against(
        dedupe_listings(filter_listings(fetched, config.search), strict=True),
        existing_listings,
        strict=True,
    )
    return candidates, existing, set(pruned_keys) | set(stored_duplicate_keys)


def run_collector(
    config: AppConfig | None = None,
    listings_path: str | Path = DEFAULT_LISTINGS_PATH,
    *,
    groups: list[str] | None = None,
    notify: bool = False,
    scroll_steps: int = 15,
    headless: bool = False,
    profile_dir: str | Path = DEFAULT_PROFILE_DIR,
    marketplace: bool = False,
    marketplace_query: str = "",
    marketplace_radius: int = 15,
    marketplace_sort: str = "creation_time_descend",
) -> dict:
    """Collect all configured groups once, then filter/score/store.

    With ``marketplace=True`` also harvests the Marketplace keyword
    search (see app/marketplace.py) in the same browser session.

    Returns a JSON-serialisable summary. Raises FacebookLoginError if
    the manual login is not completed (caller decides the exit code).
    """

    from playwright.sync_api import sync_playwright

    config = config or load_config()
    # Explicit empty list = groups skipped (e.g. Marketplace-only run).
    group_urls = config.facebook_groups if groups is None else groups
    if not group_urls and not marketplace:
        return {"fetched": 0, "kept": 0, "new": 0, "new_keys": [], "notified": 0,
                "total_stored": len(load_listings(listings_path).get("listings", [])),
                "errors": ["No Facebook groups configured."]}

    fetched: list[Listing] = []
    errors: list[str] = []
    marketplace_pruned_keys: set[str] = set()
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(profile_dir), headless=headless,
            viewport={"width": 1400, "height": 900}, locale="en-US",
        )
        page = context.pages[0] if context.pages else context.new_page()
        if group_urls:
            first_url = _chronological_group_url(group_urls[0])
        else:
            # Marketplace-only run: just need a logged-in page for
            # wait_for_login; use the same Bratislava-anchored search
            # URL the collector itself will load.
            from .marketplace import DEFAULT_QUERY, build_marketplace_search_url

            first_url = build_marketplace_search_url(
                marketplace_query or DEFAULT_QUERY,
                radius=marketplace_radius, sort=marketplace_sort,
            )
        page.goto(first_url, wait_until="domcontentloaded", timeout=60_000)
        time.sleep(5)
        _decline_cookies(page)
        wait_for_login(page)
        for group_url in group_urls:
            try:
                posts = collect_group_posts(page, group_url, scroll_steps=scroll_steps)
            except FacebookLoginError as exc:
                errors.append(f"{group_url}: {exc}")
                break
            except Exception as exc:  # one bad group must not kill the run
                errors.append(f"{group_url}: {exc}")
                continue
            for post in posts:
                listing = post_to_listing(
                    post, max_price=config.search.max_price,
                )
                if listing is not None:
                    fetched.append(listing)
        if marketplace:
            try:
                from .marketplace import (
                    collect_marketplace,
                    enrich_item_gallery,
                    is_foreign_location_item,
                    marketplace_item_to_listing,
                )

                kwargs = {"radius": marketplace_radius, "sort": marketplace_sort}
                if marketplace_query:
                    kwargs["query"] = marketplace_query
                stored_by_key = {
                    f"{raw.get('source')}:{raw.get('id')}": raw
                    for raw in load_listings(listings_path).get("listings", [])
                    if isinstance(raw, dict)
                }
                for item in collect_marketplace(page, **kwargs):
                    # Full galleries and the authoritative geocode live
                    # on detail pages: one extra polite visit per
                    # new-to-store item, or per stored item whose
                    # location is still unknown (entries collected
                    # before structured city capture, or whose feed
                    # node carried no location).
                    stored = stored_by_key.get(f"facebook_marketplace:{item.listing_id}")
                    if stored is None or (not stored.get("city") and not item.city):
                        item = enrich_item_gallery(page, item)
                    listing = marketplace_item_to_listing(
                        item, max_price=config.search.max_price,
                    )
                    if listing is not None:
                        fetched.append(listing)
                    elif stored is not None and is_foreign_location_item(item):
                        # Re-fetched and now provably foreign, but the
                        # stored copy (city null) would survive the
                        # store re-filter below — prune it explicitly.
                        marketplace_pruned_keys.add(
                            f"facebook_marketplace:{item.listing_id}"
                        )
            except FacebookLoginError as exc:
                errors.append(f"marketplace: {exc}")
            except Exception as exc:  # Marketplace must not kill the group run
                errors.append(f"marketplace: {exc}")
        context.close()

    candidates, existing, prune_keys = select_candidates(
        fetched, config, listings_path
    )
    scored = score_all(candidates, config.search, config.scoring)
    payload, new_keys = merge_listings(
        existing, scored, listings_path,
        prune_keys=prune_keys | marketplace_pruned_keys,
    )
    new_set = set(new_keys)
    notified = 0
    # Off by default, mirroring run_search: run_facebook.bat notifies
    # via app.notify_pending after the collection has been pushed.
    if notify and new_set:
        notified = notify_discord(
            [item for item in scored if item.key in new_set],
            max_per_run=config.discord_max_per_run,
        )
    # Best-effort: post follow-up messages for saved listings that changed.
    # No-op unless FORUM_PROXY_URL / FORUM_PROXY_SECRET are set.
    try:
        forum_check_updates()
    except Exception:
        pass
    return {
        "fetched": len(fetched),
        "kept": len(scored),
        "new": len(new_keys),
        "new_keys": new_keys,
        "notified": notified,
        "total_stored": len(payload["listings"]),
        "updated_at": payload["updated_at"],
        "errors": errors,
    }
