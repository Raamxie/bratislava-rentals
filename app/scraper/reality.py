"""reality.sk scraper ("Byty na prenájom" in Bratislava).

The server-rendered results page embeds a JSON-LD block
(``@type: ["Place", "ItemList"]``) with name, full description, price,
area, photo, URL and a structured ``amenityFeature`` array for every
card (24 per page). Parsing that is far more stable than the React
card DOM. The JSON-LD descriptions contain raw newlines inside
strings, so blocks must be parsed with ``json.loads(..., strict=False)``.

``amenityFeature`` beats free-text heuristics where present:
``Cena vrátane energií`` + ``Energie`` give the all-in price directly,
``Počet izieb / miestností`` gives the room count, and ``Vybavenie``
names the balcony/elevator/parking. Layout, furnished status (when
``Zariadenie`` is absent) and availability fall back to app.extract
heuristics on the title/description. There is no date in the JSON-LD,
so ``posted_at`` comes from the ``span.offer-date`` cards, which are
in the same order as the JSON-LD ``position``s.

There is no working server-side price filter (``?price``, ``?priceTo``,
``?cenado`` all return the unfiltered first page), so the pipeline's
hard filters handle the cap. ``?order=...`` also returns the same
TOP-pinned first page, so pages are fetched in the default order.
"""

from __future__ import annotations

import html
import json
import re
import time
from datetime import date
from typing import Any

from bs4 import BeautifulSoup

from .. import extract
from ..config import SearchConfig
from ..models import Listing
from .base import ScraperError, fetch_html

BASE_URL = "https://www.reality.sk/byty/bratislava/prenajom/"
PAGE_SIZE = 24
_LD_JSON_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL
)
_PUBLISHED_RE = re.compile(r"Publikované:\s*(\d{1,2})\.(\d{1,2})\.(\d{4})")


def build_url(config: SearchConfig, page: int) -> str:
    return f"{BASE_URL}?page={page}"


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _amenity_map(entity: dict[str, Any]) -> dict[str, str]:
    """First value per amenity name, stringified."""

    result: dict[str, str] = {}
    for feature in entity.get("amenityFeature") or []:
        if isinstance(feature, dict) and feature.get("name") is not None:
            value = feature.get("value")
            if value is not None and str(feature["name"]) not in result:
                result[str(feature["name"])] = str(value).strip()
    return result


def _district_from_address(entity: dict[str, Any]) -> str | None:
    address = entity.get("address")
    name = address.get("name") if isinstance(address, dict) else None
    if isinstance(name, str):
        match = re.search(r"Bratislava\s*[-–]\s*(.+?)\s*$", name)
        if match:
            return match.group(1)
    return None


def _city_from_address(entity: dict[str, Any]) -> str | None:
    """Structured city from the address name ("Reality Bratislava-
    Karlova Ves" -> "Bratislava"; a foreign town -> that town, so the
    city gate can drop it even when the URL is scoped to Bratislava)."""

    address = entity.get("address")
    name = address.get("name") if isinstance(address, dict) else None
    if not isinstance(name, str) or not name.strip():
        return None
    cleaned = re.sub(r"^Reality\s+", "", name.strip(), flags=re.IGNORECASE)
    return re.split(r"[-–]", cleaned)[0].strip() or None


def _total_from_amenities(price: float | None, amenities: dict[str, str]) -> tuple[float | None, float | None] | None:
    """All-in price from structured amenities, or None to fall back to text."""

    included = amenities.get("Cena vrátane energií")
    if included is None:
        return None
    if price is None:
        return None
    if included.lower() in {"áno", "ano", "yes", "true"}:
        return price, None
    if included.lower() in {"nie", "no", "false"}:
        energy = extract.parse_sk_number(amenities.get("Energie", ""))
        if energy is not None:
            return round(price + energy, 2), energy
    return None


def _furnished_from_amenities(amenities: dict[str, str]) -> bool | None:
    value = amenities.get("Zariadenie")
    if not value:
        return None
    lowered = value.lower()
    if lowered.startswith("nezariaden"):
        return False
    if "zariaden" in lowered:
        return True
    return None


def _listing_from_entity(entity: dict[str, Any], posted_at: str | None = None) -> Listing | None:
    url = entity.get("url")
    if not url:
        return None
    listing_id = str(url).rstrip("/").split("/")[-1]
    if not listing_id:
        return None

    offers = entity.get("offers")
    first_offer = offers[0] if isinstance(offers, list) and offers else offers
    price = _as_float(first_offer.get("price")) if isinstance(first_offer, dict) else None
    area = _as_float((entity.get("floorSize") or {}).get("value"))

    amenities = _amenity_map(entity)
    if area is None and "Úžitková plocha" in amenities:
        area = extract.parse_sk_number(amenities["Úžitková plocha"])

    rooms = None
    if "Počet izieb / miestností" in amenities:
        parsed_rooms = extract.parse_sk_number(amenities["Počet izieb / miestností"])
        if parsed_rooms is not None:
            rooms = int(parsed_rooms)

    image = entity.get("image")
    image_url = image[0] if isinstance(image, list) and image else image
    image_url = html.unescape(str(image_url)) if image_url else None

    title = str(entity.get("name", "")).strip()
    description = str(entity.get("description", "") or "")

    layout_class, layout_raw = extract.classify_layout(title, description, rooms)
    available_from, immediately, unknown = extract.detect_availability(title, description)
    totals = _total_from_amenities(price, amenities)
    if totals is None:
        total_price, services = extract.detect_total_price(price, description)
    else:
        total_price, services = totals
    furnished = _furnished_from_amenities(amenities)
    if furnished is None:
        furnished = extract.detect_furnished(title, description)
    text_amenities = extract.detect_amenities(description)
    equipment = amenities.get("Vybavenie", "").lower()
    balcony_count = extract.parse_sk_number(amenities.get("Počet balkónov", ""))
    balcony = (
        text_amenities["balcony"]
        or bool(re.search(r"balkón|lodžia|terasa", equipment))
        or (balcony_count is not None and balcony_count > 0)
    )
    elevator = text_amenities["elevator"] or "výťah" in equipment
    parking = text_amenities["parking"] or bool(
        re.search(r"garáž|parkov", equipment)
    )

    return Listing(
        id=listing_id,
        source="reality",
        title=title,
        url=str(url),
        price=price,
        total_price=total_price,
        services=services,
        area=area if area is not None else extract.detect_area(description),
        rooms=rooms,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=_district_from_address(entity)
        or extract.detect_district(title, description),
        city=_city_from_address(entity),
        furnished=furnished,
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=image_url,
        image_urls=[image_url] if image_url else [],
        category="Byt na prenájom",
        description=description,
        balcony=balcony,
        elevator=elevator,
        parking=parking,
        posted_at=posted_at,
    )


def _published_dates(html_text: str) -> list[str | None]:
    """'Publikované: DD.MM.YYYY' dates in card order (zip with JSON-LD)."""

    soup = BeautifulSoup(html_text, "html.parser")
    dates: list[str | None] = []
    for span in soup.select("span.offer-date"):
        match = _PUBLISHED_RE.search(span.get_text(" ", strip=True))
        if not match:
            continue
        day, month, year = (int(match.group(i)) for i in (1, 2, 3))
        try:
            dates.append(date(year, month, day).isoformat())
        except ValueError:
            dates.append(None)
    return dates


def parse_results_page(html: str) -> list[Listing]:
    """Parse one results page. Raises ScraperError if no listings block."""

    for block in _LD_JSON_RE.findall(html):
        try:
            # strict=False: descriptions contain raw newlines in strings.
            data = json.loads(block, strict=False)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        types = data.get("@type")
        if not (isinstance(types, list) and "ItemList" in types):
            continue
        elements = data.get("itemListElement")
        if not isinstance(elements, list) or not elements:
            continue
        entities = [
            element.get("mainEntity")
            for element in elements
            if isinstance(element, dict) and isinstance(element.get("mainEntity"), dict)
        ]
        if not entities:
            continue  # e.g. BreadcrumbList also has itemListElement
        dates = _published_dates(html)
        use_dates = len(dates) == len(entities)
        listings = [
            listing
            for index, entity in enumerate(entities)
            for listing in [_listing_from_entity(entity, dates[index] if use_dates else None)]
            if listing is not None
        ]
        if listings:
            return listings
    raise ScraperError("No ItemList JSON-LD found on reality.sk page")


class RealityScraper:
    name = "reality"

    def fetch(self, config: SearchConfig) -> list[Listing]:
        """Fetch up to config.pages pages, politely."""

        listings: list[Listing] = []
        for page in range(1, config.pages + 1):
            if page > 1 and config.delay_seconds > 0:
                time.sleep(config.delay_seconds)
            html_text = fetch_html(build_url(config, page), timeout=config.request_timeout)
            page_listings = parse_results_page(html_text)
            listings.extend(page_listings)
            if len(page_listings) < PAGE_SIZE:
                break  # last page
        return listings
