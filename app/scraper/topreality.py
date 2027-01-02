"""topreality.sk scraper ("Byty na prenájom" in Bratislava).

The room-type search pages (``/bratislava/byty/<room>/prenajom/``)
are server-rendered HTML, rentals only. The site is mid-migration
to a Next.js app and the same URL is served by either generation
intermittently, so ``parse_results_page`` handles both:

* Legacy: 16 ``div.row.estate`` cards per page. There is no
  JSON-LD, so cards are parsed with BeautifulSoup. The reliable
  machine-readable fields are the GA4 ``data-ga4-container-*``
  attributes on the card (id, name, price, currency, room
  category); the DOM supplies the area, location, photo
  (``data-src``; ``src`` is a placeholder) and the ``li.date``
  posting date. Rental prices are marked
  ``data-ga4-container-currency="€/mesiac"`` and the visible
  ``.price`` shows ``base + services € / mesiac``; sales use
  currency ``EUR`` and a single lump price.
* New (Next.js): 25 ``article.group`` cards per page whose data
  lives only in the rendered text (single monthly ``€/mes.``
  price, ``Bratislava-<district>`` location, ``<n> izbový byt``
  + ``m²`` meta line, ``d.m.yyyy`` date) and a ``/detail/<slug>/
  <id>/`` link. Most new cards carry ``/mes.``; a few rentals
  show a bare ``€`` price and are kept only when the card text
  says prenájom (sales are dropped).

Only rentals are kept in either format. Page 2+
(``prenajom2.html``) 302-redirects to the unfiltered category
page, whose first results are the same rentals page 1 already
returned — so ``fetch`` stops a room type once a page adds no
new ids, instead of assuming a fixed page size (16 vs 25) or
importing duplicates. A failed page no longer discards the
room types already fetched; ``fetch`` raises only when no
page at all produced listings.

1- and 0-room categories (garsonka, 1-izbovy) are not fetched: the
pipeline's hard filters exclude them anyway.
"""

from __future__ import annotations

import re
import time
from datetime import date

from bs4 import BeautifulSoup
from urllib.parse import urlsplit

from .. import extract
from ..config import SearchConfig
from ..models import Listing
from .base import ScraperError, fetch_html

BASE_URL = "https://www.topreality.sk/bratislava/byty"
HOST = "https://www.topreality.sk"
ROOM_TYPES = ("2-izbovy-byt", "3-izbovy-byt", "4-izbovy-byt")
_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_ROOM_CATEGORY_RE = re.compile(r"^(\d+)\s*izb", re.IGNORECASE)
_DETAIL_ID_RE = re.compile(r"-r(\d+)\.html")


def detail_slug(url: str) -> str | None:
    """Canonical id for a detail URL: the slug, shared by both generations.

    Legacy URLs are ``/<slug>-r<id>.html`` and Next.js URLs are
    ``/detail/<slug>/<token>/``. The numeric id and the token are
    different identifiers for the same ad, so keying on either makes
    the same flat appear as a new listing whenever the site serves
    the other generation (and its price basis can differ: legacy
    base + services vs the Next.js all-in monthly price, which
    defeats price-based dedupe). The slug is identical in both.
    """

    path = urlsplit(url).path.strip("/")
    parts = path.split("/")
    if parts and parts[0] == "detail" and len(parts) > 1 and parts[1]:
        return parts[1]
    if parts:
        match = re.match(r"(.+)-r\d+\.html$", parts[-1])
        if match and match.group(1):
            return match.group(1)
    return None
# New-format card fields, matched against whole leaf-text strings
# (Tailwind class names are not stable enough to key on).
_NEW_PRICE_RE = re.compile(r"^([\d][\d\s.,]*)\s*€\s*(/mes\.?)?$")
_NEW_AREA_RE = re.compile(r"^([\d][\d\s.,]*)\s*m[²2]$")
_NEW_DATE_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{4}$")
_NEW_LOCATION_RE = re.compile(r"Bratislava\s*[-–]\s*([^,]+)")
_RENTAL_WORD_RE = re.compile(r"\b(?:pren[áa]j\w*|n[áa]jom)\b", re.IGNORECASE)
_SALE_WORD_RE = re.compile(r"\b(?:na\s+predaj|predaj)\b", re.IGNORECASE)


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

    listing_id = detail_slug(url) or card.get("data-idinz") or ga4.get(
        "data-ga4-container-item_id_generic"
    )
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


def _leaf_texts(article) -> list[str]:  # type: ignore[no-untyped-def]
    """Direct text of each element in the card, in document order.

    The new format has no data attributes: price, location, rooms,
    area and date are each a single leaf, while the title and
    description sit in their own elements. Reading direct strings
    keeps the (long) description from being mistaken for a field.
    """

    texts = []
    for element in article.find_all(True):
        parts = [
            str(node).strip()
            for node in element.find_all(string=True, recursive=False)
        ]
        joined = " ".join(part for part in parts if part)
        if joined:
            texts.append(joined)
    return texts


def _listing_from_new_card(article) -> Listing | None:  # type: ignore[no-untyped-def]
    heading = article.select_one("h2 a[href^='/detail/']")
    if heading is None or not heading.get("href"):
        return None
    href = str(heading["href"])
    url = href if href.startswith("http") else f"{HOST}{href}"
    listing_id = detail_slug(url) or href.rstrip("/").rsplit("/", 1)[-1]
    if not listing_id:
        return None
    title = heading.get_text(" ", strip=True)

    description_el = article.select_one("p")
    description = description_el.get_text(" ", strip=True) if description_el else ""

    price = None
    monthly = False
    area = None
    rooms = None
    city = district = None
    posted = None
    for text in _leaf_texts(article):
        price_match = _NEW_PRICE_RE.match(text)
        if price_match and price is None:
            price = extract.parse_sk_number(price_match.group(1))
            monthly = bool(price_match.group(2))
            continue
        if area is None:
            area_match = _NEW_AREA_RE.match(text)
            if area_match:
                area = extract.parse_sk_number(area_match.group(1))
                continue
        if rooms is None:
            room_match = _ROOM_CATEGORY_RE.match(text)
            if room_match:
                rooms = int(room_match.group(1))
                continue
        if city is None:
            location_match = _NEW_LOCATION_RE.search(text)
            if location_match:
                city = "Bratislava"
                district = location_match.group(1).strip()
                continue
        if posted is None and _NEW_DATE_RE.match(text):
            posted = _parse_date(text)
    if price is None:
        return None
    # A bare "€" price is a sale on an unfiltered page unless the
    # card text says it is a rental (some new-format rentals omit
    # the "/mes." suffix).
    if not monthly and not (
        _RENTAL_WORD_RE.search(f"{title}\n{description}")
        and not _SALE_WORD_RE.search(f"{title}\n{description}")
    ):
        return None

    total_price, services = extract.detect_total_price(price, description)
    layout_class, layout_raw = extract.classify_layout(title, description, rooms=rooms)
    available_from, immediately, unknown = extract.detect_availability(
        title, description
    )
    amenities = extract.detect_amenities(f"{title}\n{description}")

    image_url = None
    image_tag = article.select_one("img")
    if image_tag and image_tag.get("src") and not str(image_tag["src"]).startswith("data:"):
        image_url = str(image_tag["src"]) if str(image_tag["src"]).startswith("http") else f"{HOST}{image_tag['src']}"

    return Listing(
        id=listing_id,
        source="topreality",
        title=title,
        url=url,
        price=price,
        total_price=total_price,
        services=services,
        area=area,
        rooms=rooms,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=district or extract.detect_district(title, description),
        city=city,
        furnished=extract.detect_furnished(title, description),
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
    """Parse one results page in either site format.

    Raises ScraperError if neither legacy nor new cards are present.
    A page whose cards are all sales (e.g. a fallback ``prenajom2.html``)
    parses to an empty list, not an error.
    """

    soup = BeautifulSoup(html, "html.parser")
    legacy_cards = soup.select("div.row.estate")
    if legacy_cards:
        return [
            listing
            for card in legacy_cards
            if (listing := _listing_from_card(card)) is not None
        ]
    new_cards = soup.select("article.group")
    if new_cards:
        return [
            listing
            for card in new_cards
            if (listing := _listing_from_new_card(card)) is not None
        ]
    raise ScraperError("No listing cards found on topreality.sk page")


class ToprealityScraper:
    name = "topreality"

    def fetch(self, config: SearchConfig) -> list[Listing]:
        """Fetch up to config.pages pages per room type, politely.

        A failed page no longer aborts the run: the room types
        already fetched are kept, and a ScraperError is raised only
        when no page produced anything (so the pipeline still
        alerts on a total outage). A room type stops once a page
        adds no new ids — the ``prenajom2.html`` fallback repeats
        page 1's rentals, and page sizes differ (16 legacy / 25
        new), so a fixed-size check would misfire either way.
        """

        listings: list[Listing] = []
        errors: list[str] = []
        first_fetch = True
        for room_type in ROOM_TYPES:
            seen: set[str] = set()
            for page in range(1, config.pages + 1):
                if not first_fetch and config.delay_seconds > 0:
                    time.sleep(config.delay_seconds)
                first_fetch = False
                try:
                    html = fetch_html(
                        build_url(config, page, room_type),
                        timeout=config.request_timeout,
                    )
                    page_listings = parse_results_page(html)
                except ScraperError as exc:
                    errors.append(f"{room_type} page {page}: {exc}")
                    continue
                fresh = [item for item in page_listings if item.id not in seen]
                if not fresh:
                    break  # last page, or a duplicate-only fallback page
                seen.update(item.id for item in fresh)
                listings.extend(fresh)
        if not listings and errors:
            raise ScraperError("; ".join(errors))
        return listings
