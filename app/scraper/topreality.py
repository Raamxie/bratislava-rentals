"""topreality.sk scraper ("Byty na prenájom" in Bratislava).

The room-type search pages (``/bratislava/byty/<room>/prenajom/``)
are server-rendered HTML with 16 cards per page, rentals only.
There is no JSON-LD for listings, so cards are parsed with
BeautifulSoup from the ``div.row.estate`` blocks. The reliable
machine-readable fields are the GA4 ``data-ga4-container-*``
attributes on the card (id, name, price, currency, room category);
the DOM supplies the area, location, photo (``data-src``; ``src``
is a placeholder) and the ``li.date`` posting date.

Rental prices are marked ``data-ga4-container-currency="€/mesiac"``
and the visible ``.price`` shows ``base + services € / mesiac``;
sales use currency ``EUR`` and a single lump price. Only rentals
are kept — page 2+ (``prenajom2.html``) currently falls back to
unfiltered/sale results, so non-rental pages parse to an empty list
and ``fetch`` stops instead of importing sales.

1- and 0-room categories (garsonka, 1-izbovy) are not fetched: the
pipeline's hard filters exclude them anyway.
"""

from __future__ import annotations

import re
import time
from datetime import date

from bs4 import BeautifulSoup

from .. import extract
from ..config import SearchConfig
from ..models import Listing
from .base import ScraperError, fetch_html

BASE_URL = "https://www.topreality.sk/bratislava/byty"
HOST = "https://www.topreality.sk"
PAGE_SIZE = 16
ROOM_TYPES = ("2-izbovy-byt", "3-izbovy-byt", "4-izbovy-byt")
_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_ROOM_CATEGORY_RE = re.compile(r"^(\d+)\s*izb", re.IGNORECASE)
_DETAIL_ID_RE = re.compile(r"-r(\d+)\.html")


def build_url(config: SearchConfig, page: int, room_type: str) -> str:
    """Rentals of one room type, newest first (default order)."""

    if page <= 1:
        return f"{BASE_URL}/{room_type}/prenajom/"
    return f"{BASE_URL}/{room_type}/prenajom{page}.html"


def _parse_date(text: str) -> str | None:
    match = _DATE_RE.search(text or "")
    if not match:
        return None
    day, month, year = (int(match.group(i)) for i in (1, 2, 3))
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _parse_price_element(price_el) -> tuple[float | None, float | None]:  # type: ignore[no-untyped-def]
    """(base, services) from ``750,00 + 240,00 € / mesiac`` text."""

    if price_el is None:
        return None, None
    text = price_el.get_text(" ", strip=True)
    parts = text.split("+")

    def _number(part: str) -> float | None:
        match = re.search(r"[\d][\d\s.,]*", part)
        return extract.parse_sk_number(match.group(0)) if match else None

    return _number(parts[0]), _number(parts[1]) if len(parts) > 1 else None


def _listing_from_card(card) -> Listing | None:  # type: ignore[no-untyped-def]
    # The GA4 attributes sit on the wrapper div around ``div.row.estate``.
    ga4 = card.select_one("[data-ga4-container-item_id_generic]") or next(
        (parent for parent in card.parents if parent.get("data-ga4-container-item_id_generic")),
        None,
    )
    if ga4 is None or ga4.get("data-ga4-container-currency") != "€/mesiac":
        return None  # sales (and cards without GA4 data) are not rentals

    heading = card.select_one("h2.card-title a")
    if heading is None or not heading.get("href"):
        return None
    href = str(heading["href"])
    url = href if href.startswith("http") else f"{HOST}{href}"
    title = heading.get_text(" ", strip=True)

    listing_id = card.get("data-idinz") or ga4.get("data-ga4-container-item_id_generic")
    if not listing_id:
        match = _DETAIL_ID_RE.search(url)
        listing_id = match.group(1) if match else None
    if not listing_id:
        return None

    base, services = _parse_price_element(card.select_one("strong.price"))
    if base is None:
        base = extract.parse_sk_number(str(ga4.get("data-ga4-container-price") or ""))
    total_price = round(base + services, 2) if base is not None and services is not None else None
    if total_price is None:
        total_price, _ = extract.detect_total_price(base, "")

    area = None
    area_el = card.select_one(".tooltip-area.area-floor .value") or card.select_one(
        ".areas .value"
    )
    if area_el:
        number = re.search(r"[\d][\d\s.,]*", area_el.get_text(" ", strip=True))
        area = extract.parse_sk_number(number.group(0)) if number else None

    city = district = None
    location_city = card.select_one(".location-city")
    if location_city:
        parts = [part.strip() for part in location_city.get_text(" ", strip=True).split("-")]
        if parts and parts[0]:
            city = parts[0]
        if len(parts) > 1 and parts[1]:
            district = parts[1]

    date_el = card.select_one("li.date")
    posted = _parse_date(date_el.get_text(" ", strip=True)) if date_el else None

    image_url = None
    image_tag = card.select_one(".img-square-wrapper img")
    if image_tag:
        src = image_tag.get("data-src") or image_tag.get("src")
        if src and not str(src).startswith("data:"):
            image_url = str(src) if str(src).startswith("http") else f"{HOST}{src}"

    category = ga4.get("data-ga4-container-item_category2") or ""
    room_match = _ROOM_CATEGORY_RE.match(category.strip())
    rooms = int(room_match.group(1)) if room_match else None

    layout_class, layout_raw = extract.classify_layout(title, "", rooms=rooms)
    available_from, immediately, unknown = extract.detect_availability(title, "")
    amenities = extract.detect_amenities(title)

    return Listing(
        id=str(listing_id),
        source="topreality",
        title=title,
        url=url,
        price=base,
        total_price=total_price,
        services=services,
        area=area,
        rooms=rooms,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=district or extract.detect_district(title, ""),
        city=city,
        furnished=extract.detect_furnished(title, ""),
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=image_url,
        image_urls=[image_url] if image_url else [],
        category="Byt na prenájom",
        description="",
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=posted,
    )


def parse_results_page(html: str) -> list[Listing]:
    """Parse one results page. Raises ScraperError if no cards at all.

    A page whose cards are all sales (e.g. a fallback ``prenajom2.html``)
    parses to an empty list, not an error.
    """

    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div.row.estate")
    if not cards:
        raise ScraperError("No listing cards found on topreality.sk page")
    return [
        listing
        for card in cards
        if (listing := _listing_from_card(card)) is not None
    ]


class ToprealityScraper:
    name = "topreality"

    def fetch(self, config: SearchConfig) -> list[Listing]:
        """Fetch up to config.pages pages per room type, politely."""

        listings: list[Listing] = []
        first_fetch = True
        for room_type in ROOM_TYPES:
            for page in range(1, config.pages + 1):
                if not first_fetch and config.delay_seconds > 0:
                    time.sleep(config.delay_seconds)
                first_fetch = False
                html = fetch_html(
                    build_url(config, page, room_type), timeout=config.request_timeout
                )
                page_listings = parse_results_page(html)
                listings.extend(page_listings)
                if len(page_listings) < PAGE_SIZE:
                    break  # last page for this room type
        return listings
