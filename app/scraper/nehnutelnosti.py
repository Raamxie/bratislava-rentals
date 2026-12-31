"""nehnutelnosti.sk scraper.

The server-rendered results page embeds a JSON-LD block
(SearchResultsPage -> mainEntity ItemList) with name, price, area,
rooms, photo and URL for every card (30 per page). Parsing that is
far more stable than scraping the MUI HTML. Layout, furnished status,
utilities, district and availability are then extracted from the
free-text description with app.extract heuristics.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .. import extract
from ..config import SearchConfig
from ..models import Listing
from .base import ScraperError, fetch_html

BASE_URL = "https://www.nehnutelnosti.sk/vysledky/byty/bratislava/prenajom"
_LD_JSON_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL
)
_DETAIL_ID_RE = re.compile(r"/detail/([^/]+)/")


def build_url(config: SearchConfig, page: int) -> str:
    return (
        f"{BASE_URL}?priceTo={int(config.max_price)}&order=NEWEST&page={page}"
    )


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _listing_from_item(item: dict[str, Any]) -> Listing | None:
    url = item.get("url")
    if not url:
        return None
    id_match = _DETAIL_ID_RE.search(url)
    listing_id = id_match.group(1) if id_match else url
    price = _as_float((item.get("priceSpecification") or {}).get("price"))
    if price is None:
        price = _as_float((item.get("offers") or {}).get("price"))
    area = _as_float((item.get("floorSize") or {}).get("value"))
    try:
        rooms = int(item["numberOfRooms"]) if item.get("numberOfRooms") is not None else None
    except (TypeError, ValueError):
        rooms = None
    image = item.get("image")
    image_url = image[0] if isinstance(image, list) and image else image

    title = str(item.get("name", "")).strip()
    description = str(item.get("description", "") or "")
    category = item.get("category")
    # The results JSON-LD does not expose an address; use one only if a
    # future shape provides it, otherwise the text city gate applies.
    address = item.get("address")
    address_name = address.get("name") if isinstance(address, dict) else address
    city = (
        re.split(r"[-–]", str(address_name).strip())[0].strip() or None
        if isinstance(address_name, str) and address_name.strip()
        else None
    )

    layout_class, layout_raw = extract.classify_layout(title, description, rooms, category)
    available_from, immediately, unknown = extract.detect_availability(title, description)
    total_price, services = extract.detect_total_price(price, description)
    amenities = extract.detect_amenities(description)

    return Listing(
        id=listing_id,
        source="nehnutelnosti",
        title=title,
        url=url,
        price=price,
        total_price=total_price,
        services=services,
        area=area,
        rooms=rooms,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=extract.detect_district(title, description),
        city=city,
        furnished=extract.detect_furnished(title, description),
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=image_url,
        image_urls=[image_url] if image_url else [],
        category=category,
        description=description,
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=item.get("validFrom"),
    )


def parse_results_page(html: str) -> list[Listing]:
    """Parse one results page. Raises ScraperError if no listings block."""

    for block in _LD_JSON_RE.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        graph = data.get("@graph") if isinstance(data, dict) else None
        if not isinstance(graph, list):
            continue
        for node in graph:
            if not isinstance(node, dict) or node.get("@type") != "SearchResultsPage":
                continue
            elements = (node.get("mainEntity") or {}).get("itemListElement") or []
            listings = [
                listing
                for element in elements
                if isinstance(element, dict) and isinstance(element.get("item"), dict)
                for listing in [_listing_from_item(element["item"])]
                if listing is not None
            ]
            if listings:
                return listings
    raise ScraperError("No SearchResultsPage JSON-LD found in nehnutelnosti.sk page")


class NehnutelnostiScraper:
    name = "nehnutelnosti"

    def fetch(self, config: SearchConfig) -> list[Listing]:
        """Fetch up to config.pages pages, newest first, politely."""

        listings: list[Listing] = []
        for page in range(1, config.pages + 1):
            if page > 1 and config.delay_seconds > 0:
                time.sleep(config.delay_seconds)
            html = fetch_html(build_url(config, page), timeout=config.request_timeout)
            page_listings = parse_results_page(html)
            if not page_listings:
                break
            listings.extend(page_listings)
        return listings
