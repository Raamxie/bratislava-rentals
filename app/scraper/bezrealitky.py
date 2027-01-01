"""bezrealitky.sk scraper ("Prenájom bytu" in Bratislava).

Owner-direct listings ("bez realitky" = without a realtor), so the
inventory is distinct from the agency-heavy nehnutelnosti.sk /
reality.sk / topreality.sk feeds.

The server-rendered results page embeds a Next.js ``__NEXT_DATA__``
blob whose Apollo cache holds one ``Advert`` entity per card (15 per
page, newest first). The cache carries structured price, charges,
surface, disposition, tags (furnished/balcony/elevator/parking) and
image refs — but no description text, availability date or posted
date, so those fields stay unknown and the text heuristics only run
on the image alt text (used as the title). The JSON-LD on the same
page is much thinner (price + floor size only) and is not used.

GraphQL cache keys are argument-qualified, e.g.
``address({"locale":"SK"})`` and ``url({"filter":"RECORD_MAIN"})``.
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

BASE_URL = "https://www.bezrealitky.sk/vypis/ponuka-prenajom/byt/bratislava"
DETAIL_BASE = "https://www.bezrealitky.sk/nehnutelnosti-byty-domy/"
_NEXT_DATA_RE = re.compile(
    r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)
_DISPOSITION_RE = re.compile(r"^DISP_(\d+)(?:_(IZB|KK|(\d+)))?$")
_BALCONY_TAG_RE = re.compile(r"^(Balkón|Lodžia|Terasa)\b", re.IGNORECASE)


def build_url(config: SearchConfig, page: int) -> str:
    """Bratislava flats for rent, newest first (server-side default)."""

    return BASE_URL if page <= 1 else f"{BASE_URL}?page={page}"


def _localized(entity: dict[str, Any], field: str) -> Any:
    """Cache field keyed by locale, e.g. ``address({"locale":"SK"})``."""

    value = entity.get(field + '({"locale":"SK"})')
    if value is not None:
        return value
    return entity.get(field)


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _layout_from_disposition(disposition: Any) -> tuple[str, str | None, int | None] | None:
    """(layout_class, layout_raw, total rooms) from a DISP_* code.

    Mirrors app.extract.classify_layout's classes: >=3 rooms primary,
    2 rooms / 2+kk fallback, 1 room / 1+anything excluded.
    """

    if disposition == "GARSONIERA":
        return "excluded", "garsonka", 1
    match = _DISPOSITION_RE.match(str(disposition or ""))
    if not match:
        return None
    first = int(match.group(1))
    kind = match.group(2)
    if kind is None or kind == "IZB":
        if first >= 3:
            return "primary", f"{first}-izb", first
        if first == 2:
            return "fallback", "2 rooms", 2
        if first <= 1:
            return "excluded", None, 1
        return "primary", f"{first}-izb", first
    if kind == "KK":
        if first == 1:
            return "excluded", "1+kk", 1
        if first == 2:
            return "fallback", "2+kk", 2
        return "primary", f"{first}+kk", first
    second = int(kind)  # X+Y form, e.g. DISP_2_1, DISP_3_1
    if first == 1:
        return "excluded", f"1+{second}", first + second
    if first == 2 and second == 1:
        return "primary", "2+1", 3
    return "primary", f"{first}+{second}", first + second


def _district_from_address(address: Any) -> tuple[str | None, str | None]:
    """("Nivy", "Bratislava") from "Žellova, Bratislava - Nivy, ..."."""

    if not isinstance(address, str) or not address.strip():
        return None, None
    city = "Bratislava" if "Bratislava" in address else None
    for part in address.split(","):
        part = part.strip()
        if part.startswith("Bratislava - "):
            return part[len("Bratislava - "):].strip() or None, city
        if part.startswith("Bratislava – "):
            return part[len("Bratislava – "):].strip() or None, city
    return None, city


def _image_url(cache: dict[str, Any], ref: Any) -> str | None:
    if not isinstance(ref, dict):
        return None
    entity = cache.get(str(ref.get("__ref", "")))
    if not isinstance(entity, dict):
        return None
    return entity.get('url({"filter":"RECORD_MAIN"})') or entity.get(
        'url({"filter":"RECORD_THUMB"})'
    )


def _listing_from_advert(
    advert: dict[str, Any], cache: dict[str, Any]
) -> Listing | None:
    listing_id = advert.get("id")
    uri = advert.get("uri")
    if listing_id is None or not uri:
        return None
    if advert.get("active") is False:
        return None

    title = str(_localized(advert, "imageAltText") or "").strip().rstrip(",").strip()
    address = _localized(advert, "address")
    district, city = _district_from_address(address)
    tags = _localized(advert, "tags") or []
    tag_texts = [str(tag) for tag in tags if isinstance(tag, str)]

    price = _as_float(advert.get("price"))
    charges = _as_float(advert.get("charges"))
    if price is not None and charges is not None:
        total_price, services = round(price + charges, 2), charges
    else:
        total_price, services = extract.detect_total_price(price, title)

    layout = _layout_from_disposition(advert.get("disposition"))
    if layout is None:
        layout_class, layout_raw = extract.classify_layout(title, "")
        layout = (layout_class, layout_raw, None)
    layout_class, layout_raw, rooms = layout
    available_from, immediately, unknown = extract.detect_availability(title, "")

    furnished = None
    if "Vybavené" in tag_texts:
        furnished = True
    elif any(tag.lower().startswith("nezariaden") for tag in tag_texts):
        furnished = False

    image_urls: list[str] = []
    public_images = advert.get('publicImages({"limit":3})') or _localized(advert, "publicImages")
    for ref in public_images or []:
        url = _image_url(cache, ref)
        if url and url not in image_urls:
            image_urls.append(url)
    if not image_urls and advert.get("mainImage") is not None:
        url = _image_url(cache, advert["mainImage"])
        if url:
            image_urls.append(url)

    if not title:
        title = f"Prenájom bytu {layout_raw or ''}".strip()

    return Listing(
        id=str(listing_id),
        source="bezrealitky",
        title=title,
        url=f"{DETAIL_BASE}{uri}",
        price=price,
        total_price=total_price,
        services=services,
        area=_as_float(advert.get("surface")),
        rooms=rooms,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=district,
        city=city,
        furnished=furnished,
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=image_urls[0] if image_urls else None,
        image_urls=image_urls,
        category="Byt na prenájom",
        description="",
        balcony=any(_BALCONY_TAG_RE.match(tag) for tag in tag_texts),
        elevator="Výťah" in tag_texts,
        parking="Parkovanie" in tag_texts or "Garáž" in tag_texts,
    )


def _adverts(cache: dict[str, Any]) -> list[dict[str, Any]]:
    """Advert entities from the main listAdverts query (not similar/discounted)."""

    candidates: list[list[dict[str, Any]]] = []
    for key, value in (cache.get("ROOT_QUERY") or {}).items():
        if not isinstance(key, str) or not key.startswith("listAdverts("):
            continue
        if "discountedOnly" in key:
            continue
        if not isinstance(value, dict) or not isinstance(value.get("list"), list):
            continue
        adverts = [
            cache[ref["__ref"]]
            for ref in value["list"]
            if isinstance(ref, dict)
            and isinstance(cache.get(str(ref.get("__ref", ""))), dict)
        ]
        candidates.append(adverts)
    if not candidates:
        return []
    # The main query is the longest list; discounted/similar ones are short.
    return max(candidates, key=len)


def parse_results_page(html: str) -> list[Listing]:
    """Parse one results page. Raises ScraperError if no listing data."""

    match = _NEXT_DATA_RE.search(html)
    if not match:
        raise ScraperError("No __NEXT_DATA__ found on bezrealitky.sk page")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ScraperError(f"Unparseable __NEXT_DATA__ on bezrealitky.sk: {exc}") from exc
    cache = (data.get("props") or {}).get("pageProps", {}).get("apolloCache")
    if not isinstance(cache, dict):
        raise ScraperError("No Apollo cache found in bezrealitky.sk __NEXT_DATA__")
    adverts = _adverts(cache)
    if not adverts:
        raise ScraperError("No usable listings on bezrealitky.sk page")
    return [
        listing
        for advert in adverts
        if (listing := _listing_from_advert(advert, cache)) is not None
    ]


class BezrealitkyScraper:
    name = "bezrealitky"

    def fetch(self, config: SearchConfig) -> list[Listing]:
        """Fetch up to config.pages pages, newest first, politely."""

        listings: list[Listing] = []
        for page in range(1, config.pages + 1):
            if page > 1 and config.delay_seconds > 0:
                time.sleep(config.delay_seconds)
            html = fetch_html(build_url(config, page), timeout=config.request_timeout)
            # No early break: pages beyond the first can be all-inactive
            # (active=False) while later pages still have live ads, and
            # parse_results_page returns [] for those instead of raising.
            listings.extend(parse_results_page(html))
        return listings
