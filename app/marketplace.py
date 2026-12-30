"""Local, logged-in Facebook Marketplace collector.

Marketplace has no public search API, so — like the group collector —
this drives a headed browser with the user's persistent profile and
harvests the ``/api/graphql/`` feed JSON the page itself loads. Feed
listing nodes carry the title, price amount, city, primary photo and
``creation_time`` directly. The full ``listing_photos`` gallery only
shows up on the detail page, so new-to-store items get one extra polite
detail visit (see ``enrich_item_gallery``) to upgrade the 261px primary
photo to the 720px gallery; already-stored items are not re-visited.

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
from dataclasses import dataclass, field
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
    image_urls: list[str] = field(default_factory=list)  # full gallery, first == image_url
    posted_at: str | None = None
    category_id: str | None = None


# ---------------------------------------------------------------------------
# Parsing (pure functions — unit tested offline against captured fixtures)
# ---------------------------------------------------------------------------

def _extract_image_uris(value: object, out: list[str]) -> None:
    """Collect ``image.uri`` strings from a photo subtree, in order."""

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
            _extract_image_uris(item, out)
    elif isinstance(value, list):
        for item in value:
            _extract_image_uris(item, out)


def _collect_listing_photos(node: object, galleries: dict[str, list[str]]) -> None:
    """First pass: map listing id -> ``listing_photos``/``photos`` URIs.

    Detail-page responses carry the full gallery on a bare node with the
    same ``id`` (no title/price), separate from the listing node itself,
    so galleries are gathered before items are built. Search-feed nodes
    usually carry only ``primary_listing_photo`` — handled in
    ``_node_to_item`` — but a ``listing_photos`` list on the node itself
    is picked up here too.
    """

    if isinstance(node, dict):
        listing_id = node.get("id")
        if isinstance(listing_id, (str, int)):
            for key in ("listing_photos", "photos"):
                value = node.get(key)
                if isinstance(value, (list, dict)):
                    uris: list[str] = []
                    _extract_image_uris(value, uris)
                    if uris:
                        merged = galleries.setdefault(str(listing_id), [])
                        merged += [url for url in uris if url not in merged]
        for value in node.values():
            _collect_listing_photos(value, galleries)
    elif isinstance(node, list):
        for item in node:
            _collect_listing_photos(item, galleries)


def _walk(
    node: object,
    found: dict[str, RawMarketplaceItem],
    galleries: dict[str, list[str]],
) -> None:
    if isinstance(node, dict):
        if "marketplace_listing_title" in node and isinstance(node.get("listing_price"), dict):
            item = _node_to_item(node, galleries)
            if item is not None and item.listing_id not in found:
                found[item.listing_id] = item
        for value in node.values():
            _walk(value, found, galleries)
    elif isinstance(node, list):
        for item in node:
            _walk(item, found, galleries)


def _node_to_item(
    node: dict, galleries: dict[str, list[str]] | None = None
) -> RawMarketplaceItem | None:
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
    if isinstance(photo, dict) and isinstance(photo.get("image"), dict) and isinstance(
        photo["image"].get("uri"), str
    ):
        image_url = photo["image"]["uri"]
    # Gallery: primary first, then any listing_photos on this node or
    # collected from a separate node for the same id (detail pages).
    image_urls: list[str] = []
    if image_url:
        image_urls.append(image_url)
    for key in ("listing_photos", "photos"):
        if isinstance(node.get(key), (list, dict)):
            _extract_image_uris(node[key], image_urls)
    if galleries:
        image_urls += [
            url for url in galleries.get(str(listing_id), []) if url not in image_urls
        ]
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
        image_urls=image_urls,
        posted_at=posted_at,
        category_id=str(node["marketplace_listing_category_id"])
        if isinstance(node.get("marketplace_listing_category_id"), (str, int))
        else None,
    )


def parse_marketplace_body(body: str) -> list[RawMarketplaceItem]:
    """Parse one ``/api/graphql/`` response body (NDJSON) into items."""

    objects: list[object] = []
    for line in (body or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            objects.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    galleries: dict[str, list[str]] = {}
    for obj in objects:
        _collect_listing_photos(obj, galleries)
    found: dict[str, RawMarketplaceItem] = {}
    for obj in objects:
        _walk(obj, found, galleries)
    return list(found.values())


def merge_marketplace_items(*batches: list[RawMarketplaceItem]) -> list[RawMarketplaceItem]:
    found: dict[str, RawMarketplaceItem] = {}
    for batch in batches:
        for item in batch:
            existing = found.get(item.listing_id)
            if existing is None:
                found[item.listing_id] = item
            else:
                # Keep the first capture, but union its photo gallery —
                # a later batch may carry the full listing_photos.
                for url in item.image_urls:
                    if url not in existing.image_urls:
                        existing.image_urls.append(url)
                if not existing.image_url and item.image_url:
                    existing.image_url = item.image_url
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

    image_urls = list(item.image_urls)
    if item.image_url and item.image_url not in image_urls:
        image_urls.insert(0, item.image_url)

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
        image_url=image_urls[0] if image_urls else None,
        image_urls=image_urls,
        category="Facebook Marketplace",
        description=text,
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=item.posted_at,
        verified=None,  # not live-verified; see module docstring
    )


def galleries_from_html(html_text: str) -> dict[str, list[str]]:
    """Map listing id -> photo URIs from a detail page's embedded JSON."""

    from bs4 import BeautifulSoup

    galleries: dict[str, list[str]] = {}
    soup = BeautifulSoup(html_text or "", "html.parser")
    for script in soup.select("script[type='application/json']"):
        try:
            _collect_listing_photos(json.loads(script.string or ""), galleries)
        except json.JSONDecodeError:
            continue
    return galleries


def apply_gallery(item: RawMarketplaceItem, galleries: dict[str, list[str]]) -> RawMarketplaceItem:
    """Union a detail-page gallery into an item (primary photo stays first)."""

    for url in galleries.get(item.listing_id, []):
        if url not in item.image_urls:
            item.image_urls.append(url)
    if not item.image_url and item.image_urls:
        item.image_url = item.image_urls[0]
    return item


def enrich_item_gallery(page, item: RawMarketplaceItem, *, delay: float = 1.5) -> RawMarketplaceItem:
    """One detail-page visit to pick up an item's full photo gallery.

    Falls back to the item unchanged on any navigation/parse failure.
    """

    try:
        page.goto(
            f"https://www.facebook.com/marketplace/item/{item.listing_id}/",
            wait_until="domcontentloaded",
            timeout=60_000,
        )
        time.sleep(delay)
        _decline_cookies(page)
        if _is_login_page(page):
            return item
        apply_gallery(item, galleries_from_html(page.content()))
    except Exception:
        pass
    return item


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
