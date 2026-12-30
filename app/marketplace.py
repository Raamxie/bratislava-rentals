"""Local, logged-in Facebook Marketplace collector.

Marketplace has no public search API, so — like the group collector —
this drives a headed browser with the user's persistent profile and
harvests the ``/api/graphql/`` feed JSON the page itself loads. Feed
listing nodes carry the title, price amount, city, photo and
``creation_time`` directly, so no detail-page visits are needed.

The keyword search is geography-blind (it returns Nitra, Žilina, ...),
so ``marketplace_item_to_listing`` gates on the feed node's location:
the region code (``state``) must be ``BL`` (Bratislava region, which
keeps the suburbs) when known, falling back to a title blacklist when
the node carries no usable location. Items are *not* live-verified
(``verified`` stays ``None``).

Requires the one-time EU DMA consent interstitial to have been clicked
through by the user; the collector stops on a login/consent wall.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote

from . import extract
from .facebook_collector import FacebookLoginError, _decline_cookies, _is_login_page
from .facebook_collector import is_room_only_offer, is_sale_post, is_seeker_post
from .models import Listing

# City id observed in the search URL after consent; the search itself
# is keyword-based, so this only scopes the page, not the results.
BRATISLAVA_CITY_ID = "112464962113189"
DEFAULT_QUERY = "prenájom bytu Bratislava"

# Verified against a logged-in capture of item 4304683253089888 (see
# scripts/fb_capture_item.py): the listing node carries its real
# location as ``location.reverse_geocode_detailed`` (city/state/postal
# code) plus coordinates, and search-feed nodes use
# ``location.reverse_geocode`` with the same city/state shape. The
# ``state`` code is authoritative when present; ``BL`` is the
# Bratislava region, so suburbs (Senec, Pezinok, Stupava, ...) stay
# in. When a node has no location at all, fall back to the title
# blacklist below: drop titles naming a clearly foreign town unless
# they also show Bratislava evidence (the city word or a district).
_NON_BRATISLAVA_RE = re.compile(
    r"\b(košice|žilina|martin|nitra|trnava|prešov|banská\s+bystrica|"
    r"poprad|trenčín|piešťany|komárno|levice|dunajská\s+stred[ane]?|"
    r"šaľa|nové\s+zámky|brezno|zvolen|hlohovec|nové\s+mesto\s+nad\s+v[áa]hom|"
    r"čadca|dolný\s+kubín|michalovce|humenné|kežmarok|levoča|"
    r"spišská\s+nová\s+ves|bardejov|lučenec|púchov|partizánske|"
    r"kittsee|győr|bratislava\s*–?\s*košice)\b",
    re.IGNORECASE,
)


@dataclass
class RawMarketplaceItem:
    listing_id: str
    title: str
    price: float | None = None
    city: str | None = None
    state: str | None = None  # region code, e.g. "BL" (Bratislava), "TA" (Trnava)
    image_url: str | None = None
    posted_at: str | None = None
    category_id: str | None = None


# ---------------------------------------------------------------------------
# Parsing (pure functions — unit tested offline against captured fixtures)
# ---------------------------------------------------------------------------

def _walk(node: object, found: dict[str, RawMarketplaceItem]) -> None:
    if isinstance(node, dict):
        if "marketplace_listing_title" in node and isinstance(node.get("listing_price"), dict):
            item = _node_to_item(node)
            if item is not None and item.listing_id not in found:
                found[item.listing_id] = item
        for value in node.values():
            _walk(value, found)
    elif isinstance(node, list):
        for item in node:
            _walk(item, found)


def _node_to_item(node: dict) -> RawMarketplaceItem | None:
    listing_id = node.get("id")
    title = node.get("marketplace_listing_title")
    if not isinstance(listing_id, (str, int)) or not isinstance(title, str):
        return None
    price = None
    amount = (node.get("listing_price") or {}).get("amount")
    try:
        price = float(amount)
    except (TypeError, ValueError):
        price = None
    city = state = None
    location = node.get("location") or {}
    if not isinstance(location, dict):
        location = {}
    # Detail pages use reverse_geocode_detailed; search-feed nodes use
    # reverse_geocode. Both carry city/state; prefer the detailed one.
    for key in ("reverse_geocode_detailed", "reverse_geocode"):
        reverse = location.get(key)
        if isinstance(reverse, dict):
            if isinstance(reverse.get("city"), str):
                city = reverse["city"]
            if isinstance(reverse.get("state"), str):
                state = reverse["state"]
            if city and state:
                break
    image_url = None
    photo = node.get("primary_listing_photo") or {}
    if isinstance(photo.get("image"), dict) and isinstance(photo["image"].get("uri"), str):
        image_url = photo["image"]["uri"]
    posted_at = None
    creation_time = node.get("creation_time")
    if isinstance(creation_time, (int, float)):
        try:
            posted_at = datetime.fromtimestamp(creation_time, tz=timezone.utc).isoformat(
                timespec="seconds"
            )
        except (OverflowError, OSError, ValueError):
            posted_at = None
    return RawMarketplaceItem(
        listing_id=str(listing_id),
        title=title.strip(),
        price=price,
        city=city,
        state=state,
        image_url=image_url,
        posted_at=posted_at,
        category_id=str(node["marketplace_listing_category_id"])
        if isinstance(node.get("marketplace_listing_category_id"), (str, int))
        else None,
    )


def parse_marketplace_body(body: str) -> list[RawMarketplaceItem]:
    """Parse one ``/api/graphql/`` response body (NDJSON) into items."""

    found: dict[str, RawMarketplaceItem] = {}
    for line in (body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            _walk(json.loads(line), found)
        except json.JSONDecodeError:
            continue
    return list(found.values())


def merge_marketplace_items(*batches: list[RawMarketplaceItem]) -> list[RawMarketplaceItem]:
    found: dict[str, RawMarketplaceItem] = {}
    for batch in batches:
        for item in batch:
            found.setdefault(item.listing_id, item)
    return list(found.values())


def marketplace_item_to_listing(
    item: RawMarketplaceItem,
    *,
    max_price: float = 1000.0,
) -> Listing | None:
    """Turn a Marketplace feed item into a Listing, or None if unusable."""

    if not item.title or len(item.title) < 5:
        return None
    if item.state and item.state.upper() != "BL":
        return None  # known region is not Bratislava — no title rescue
    if _NON_BRATISLAVA_RE.search(item.title) and not (
        re.search(r"\bbratislava\b", item.title, re.IGNORECASE)
        or extract.detect_district(item.title, item.title) is not None
    ):
        return None  # names a foreign town and shows no Bratislava evidence
    if item.price is None or item.price > max_price or item.price < 50:
        return None  # out of budget, implausibly low, or unpriced
    if is_seeker_post(item.title) or is_room_only_offer(item.title) or is_sale_post(item.title):
        return None

    text = item.title
    layout_class, layout_raw = extract.classify_layout(text, text)
    available_from, immediately, unknown = extract.detect_availability(text, text)
    total_price, services = extract.detect_total_price(item.price, text)
    amenities = extract.detect_amenities(text)

    return Listing(
        id=item.listing_id,
        source="facebook_marketplace",
        title=item.title[:140],
        url=f"https://www.facebook.com/marketplace/item/{item.listing_id}/",
        price=item.price,
        total_price=total_price,
        services=services,
        area=extract.detect_area(text),
        rooms=None,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=extract.detect_district(text, text),
        furnished=extract.detect_furnished(text, text),
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=item.image_url,
        category="Facebook Marketplace",
        description=text,
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=item.posted_at,
        verified=None,  # not live-verified; see module docstring
    )


# ---------------------------------------------------------------------------
# Browser driver (headed, manual login, persistent profile)
# ---------------------------------------------------------------------------

def collect_marketplace(
    page,
    *,
    query: str = DEFAULT_QUERY,
    scroll_steps: int = 12,
    scroll_px: int = 900,
    delay: float = 1.5,
) -> list[RawMarketplaceItem]:
    """Scroll a Marketplace keyword search, harvesting feed JSON."""

    url = (
        f"https://www.facebook.com/marketplace/{BRATISLAVA_CITY_ID}/search/"
        f"?query={quote(query)}&locationQuery=Bratislava"
    )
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
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        time.sleep(6)
        _decline_cookies(page)
        if "/privacy/consent/" in page.url:
            raise FacebookLoginError(
                "Marketplace consent interstitial — click through it once "
                "in the browser, then re-run."
            )
        if _is_login_page(page):
            raise FacebookLoginError("Login wall on Marketplace search — stopping.")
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
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
    return merge_marketplace_items(
        *[parse_marketplace_body(body) for body in captured_bodies]
    )
