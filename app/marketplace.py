"""Local, logged-in Facebook Marketplace collector.

Marketplace has no public search API, so — like the group collector —
this drives a headed browser with the user's persistent profile and
harvests the ``/api/graphql/`` feed JSON the page itself loads. Feed
listing nodes carry the title, price amount, city, primary photo and
``creation_time`` directly. The full ``listing_photos`` gallery only
shows up on the detail page, so new-to-store items get one extra polite
detail visit (see ``enrich_item_gallery``) to upgrade the 261px primary
photo to the 720px gallery; already-stored items are not re-visited.

The search is anchored on the ``bratislava`` location slug with a
15 km radius and newest-first sort (see
``build_marketplace_search_url``). That narrows the feed (54/72
Bratislava in a live probe vs 48/72 for the old numeric-ID URL) but
``radius`` is only a soft hint — Facebook still returns keyword
matches from Piešťany, Trnava, Nitra, ... — so
``marketplace_item_to_listing`` still gates on the feed node's
location: a known non-``BL`` region drops outright, a known ``city``
must be Bratislava or one of its districts (suburbs such as Senec
drop, whether or not a region code was captured), and with no
location at all it falls back to the shared foreign-town text check.
Items are *not* live-verified (``verified`` stays ``None``).

Requires the one-time EU DMA consent interstitial to have been clicked
through by the user; the collector stops on a login/consent wall.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlencode

from . import extract
from .facebook_collector import FacebookLoginError, _decline_cookies, _is_login_page
from .facebook_collector import is_sale_post, is_seeker_post
from .models import Listing

# Location slug for the search URL. The old numeric city id
# (112464962113189) plus ``locationQuery=Bratislava`` was geography-
# blind in practice (48/72 Bratislava in a live probe). The slug
# anchors the search server-side (``location_id: "bratislava"`` in the
# SSR payload, verified live), and ``radius``/``sortBy`` are honoured
# as rendered ("Within 15 km", "Sort by: Date"). Radius is still only
# a soft hint, so the city/state gate in ``marketplace_item_to_listing``
# remains authoritative.
MARKETPLACE_LOCATION_SLUG = "bratislava"
MARKETPLACE_RADIUS_KM = 15
MARKETPLACE_SORT = "creation_time_descend"  # newest first
DEFAULT_QUERY = "prenájom bytu Bratislava"


def build_marketplace_search_url(
    query: str = DEFAULT_QUERY,
    radius: int = MARKETPLACE_RADIUS_KM,
    sort: str = MARKETPLACE_SORT,
) -> str:
    """Bratislava-anchored Marketplace search URL.

    ``sortBy``/``radius`` are URL parameters Facebook honours as
    rendered in the page header; they do not replace the post-filter
    location gate (see module docstring).
    """

    params: dict[str, str] = {"query": query, "radius": str(radius)}
    if sort:
        params["sortBy"] = sort
    return (
        f"https://www.facebook.com/marketplace/{MARKETPLACE_LOCATION_SLUG}"
        f"/search/?{urlencode(params)}"
    )

# Verified against a logged-in capture of item 4304683253089888 (see
# scripts/fb_capture_item.py): the listing node carries its real
# location as ``location.reverse_geocode_detailed`` (city/state/postal
# code) plus coordinates, and search-feed nodes use
# ``location.reverse_geocode`` with the same city/state shape. The
# ``state`` code is authoritative when present; ``BL`` alone is not
# enough — the node's ``city`` must be Bratislava or one of its
# districts, so suburbs (Senec, Pezinok, Stupava, ...) drop. With no
# location at all, ``extract.is_foreign_location`` drops titles naming
# a foreign town unless they also show Bratislava evidence.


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


def _extract_location(location: object) -> tuple[str | None, str | None]:
    """(city, state) from a node's ``location`` subtree, or (None, None).

    Detail pages use ``reverse_geocode_detailed``; search-feed nodes use
    ``reverse_geocode``. Both carry city/state; the detailed one wins
    per-field (a detailed city is not overwritten by a plainer reverse
    geocode, and a missing detailed state can still be filled in).
    """

    if not isinstance(location, dict):
        return None, None
    city = state = None
    for key in ("reverse_geocode_detailed", "reverse_geocode"):
        reverse = location.get(key)
        if not isinstance(reverse, dict):
            continue
        if city is None and isinstance(reverse.get("city"), str) and reverse["city"]:
            city = reverse["city"]
        if state is None and isinstance(reverse.get("state"), str) and reverse["state"]:
            state = reverse["state"]
        if city and state:
            break
    return city, state


def _walk(
    node: object,
    found: dict[str, RawMarketplaceItem],
    galleries: dict[str, list[str]],
) -> None:
    if isinstance(node, dict):
        if "marketplace_listing_title" in node and isinstance(node.get("listing_price"), dict):
            item = _node_to_item(node, galleries)
            if item is not None:
                existing = found.get(item.listing_id)
                if existing is None:
                    found[item.listing_id] = item
                else:
                    # First capture wins for title/price/photos, but a
                    # location-less first node must not shadow a later
                    # capture that carries city/state (the Piešťany item
                    # arrived exactly this way and stayed on the page).
                    if not existing.city and item.city:
                        existing.city = item.city
                    if not existing.state and item.state:
                        existing.state = item.state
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
    city, state = _extract_location(node.get("location"))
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
                # a later batch may carry the full listing_photos — and
                # backfill a location the first capture did not carry.
                for url in item.image_urls:
                    if url not in existing.image_urls:
                        existing.image_urls.append(url)
                if not existing.image_url and item.image_url:
                    existing.image_url = item.image_url
                if not existing.city and item.city:
                    existing.city = item.city
                if not existing.state and item.state:
                    existing.state = item.state
    return list(found.values())


def is_foreign_location_item(item: RawMarketplaceItem) -> bool:
    """True when the item's known location is outside Bratislava.

    A known non-``BL`` region drops outright, and a known ``city`` is
    checked on its own — a foreign city with *no* region code must drop
    too (checking it only when a state was present let Piešťany/TA-style
    items through whenever the feed node carried just the city). With
    neither city nor state, fall back to the title's town.
    """

    if item.state and item.state.upper() != "BL":
        return True
    if item.city and extract.is_foreign_location("", "", city=item.city):
        return True
    if not item.city and not item.state and extract.is_foreign_location(
        item.title, item.title
    ):
        return True
    return False


def marketplace_item_to_listing(
    item: RawMarketplaceItem,
    *,
    max_price: float = 1000.0,
) -> Listing | None:
    """Turn a Marketplace feed item into a Listing, or None if unusable."""

    if not item.title or len(item.title) < 5:
        return None
    if is_foreign_location_item(item):
        return None
    if item.price is None or item.price > max_price or item.price < 50:
        return None  # out of budget, implausibly low, or unpriced
    if (
        is_seeker_post(item.title)
        or extract.is_single_room_offer(item.title, item.title)
        or is_sale_post(item.title)
    ):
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
        city=item.city,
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


def locations_from_html(html_text: str) -> dict[str, tuple[str | None, str | None]]:
    """Map listing id -> (city, state) from a detail page's embedded JSON.

    The detail page carries the authoritative ``reverse_geocode_detailed``
    even when the search feed node had no location at all; enrichment
    previously threw that away and only kept the photo gallery.
    """

    from bs4 import BeautifulSoup

    locations: dict[str, tuple[str | None, str | None]] = {}
    soup = BeautifulSoup(html_text or "", "html.parser")
    for script in soup.select("script[type='application/json']"):
        try:
            payload = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        def _collect(node: object) -> None:
            if isinstance(node, dict):
                listing_id = node.get("id")
                if isinstance(listing_id, (str, int)) and isinstance(
                    node.get("location"), dict
                ):
                    city, state = _extract_location(node["location"])
                    if city or state:
                        known_city, known_state = locations.get(str(listing_id), (None, None))
                        locations[str(listing_id)] = (
                            known_city or city,
                            known_state or state,
                        )
                for value in node.values():
                    _collect(value)
            elif isinstance(node, list):
                for item in node:
                    _collect(item)

        _collect(payload)
    return locations


def apply_location(
    item: RawMarketplaceItem, locations: dict[str, tuple[str | None, str | None]]
) -> RawMarketplaceItem:
    """Fill a missing city/state from a detail page's geocode."""

    city, state = locations.get(item.listing_id, (None, None))
    if not item.city and city:
        item.city = city
    if not item.state and state:
        item.state = state
    return item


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
        apply_location(item, locations_from_html(page.content()))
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
    radius: int = MARKETPLACE_RADIUS_KM,
    sort: str = MARKETPLACE_SORT,
    scroll_steps: int = 12,
    scroll_px: int = 900,
    delay: float = 1.5,
) -> list[RawMarketplaceItem]:
    """Scroll a Bratislava-anchored Marketplace search, harvesting feed JSON."""

    url = build_marketplace_search_url(query, radius=radius, sort=sort)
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
        if f"/marketplace/{MARKETPLACE_LOCATION_SLUG}/" not in page.url:
            # A redirect (e.g. to /marketplace/category/search/) drops
            # the Bratislava anchor entirely; harvesting then would
            # collect a geography-blind feed. Fail loudly instead.
            raise FacebookLoginError(
                f"Marketplace search redirected away from the Bratislava "
                f"location: {page.url}"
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
