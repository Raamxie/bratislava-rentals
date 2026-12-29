"""bazos.sk scraper (reality.bazos.sk, "Byty na prenájom" category).

Unlike nehnutelnosti.sk there is no structured JSON-LD, so cards are
parsed with BeautifulSoup from the server-rendered HTML (40 per page).
The location filter is a GET form: hlokalita=Bratislava resolves to a
postal-code id and the site forces a 25 km radius (humkreis), so
neighbouring towns can appear — district detection + hard filters
handle that downstream.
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

BASE_URL = "https://reality.bazos.sk/prenajmu/byt/"
# Detail pages live on reality.bazos.sk; www.bazos.sk/inzerat/... 404s.
DETAIL_BASE = "https://reality.bazos.sk"
PAGE_SIZE = 40


def normalize_detail_url(url: str) -> str:
    """Rewrite legacy www.bazos.sk detail links to the reality subdomain."""

    if url.startswith("https://www.bazos.sk/inzerat/"):
        return DETAIL_BASE + url[len("https://www.bazos.sk"):]
    return url
_INZERAT_RE = re.compile(r"/inzerat/(\d+)/")
_DATE_RE = re.compile(r"\[\s*(\d{1,2})\.(\d{1,2})\.?\s*(\d{4})\s*\]")


def build_url(config: SearchConfig, page: int) -> str:
    offset = "" if page <= 1 else f"{(page - 1) * PAGE_SIZE}/"
    return (
        f"{BASE_URL}{offset}?hlokalita=Bratislava&humkreis=25"
        f"&cenado={int(config.max_price)}"
    )


def _parse_date(text: str) -> str | None:
    match = _DATE_RE.search(text or "")
    if not match:
        return None
    day, month, year = (int(match.group(i)) for i in (1, 2, 3))
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _listing_from_card(card) -> Listing | None:  # type: ignore[no-untyped-def]
    heading = card.select_one("h2.nadpis a")
    if heading is None or not heading.get("href"):
        return None
    href = str(heading["href"])
    id_match = _INZERAT_RE.search(href)
    if not id_match:
        return None
    url = normalize_detail_url(href if href.startswith("http") else f"{DETAIL_BASE}{href}")
    title = heading.get_text(" ", strip=True)

    image_tag = card.select_one("img.obrazek")
    image_url = str(image_tag["src"]) if image_tag and image_tag.get("src") else None

    popis = card.select_one("div.popis")
    description = popis.get_text("\n", strip=True) if popis else ""

    price = None
    price_el = card.select_one("div.inzeratycena")
    if price_el:
        price = extract.parse_sk_number(
            price_el.get_text(" ", strip=True).replace("€", "").strip()
        )

    location_el = card.select_one("div.inzeratylok")
    location_text = location_el.get_text(" ", strip=True) if location_el else ""

    posted = _parse_date(card.get_text(" ", strip=True))

    layout_class, layout_raw = extract.classify_layout(title, description)
    available_from, immediately, unknown = extract.detect_availability(title, description)
    total_price, services = extract.detect_total_price(price, description)
    amenities = extract.detect_amenities(description)

    return Listing(
        id=id_match.group(1),
        source="bazos",
        title=title,
        url=url,
        price=price,
        total_price=total_price,
        services=services,
        area=extract.detect_area(description),
        rooms=None,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=extract.detect_district(title, description),
        furnished=extract.detect_furnished(title, description),
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=image_url,
        category="Byt na prenájom",
        description=description,
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=posted,
    )


def parse_results_page(html: str) -> list[Listing]:
    """Parse one results page. Raises ScraperError if no listing cards."""

    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div.inzeraty.inzeratyflex")
    if not cards:
        raise ScraperError("No listing cards found on bazos.sk page")
    listings = [
        listing
        for card in cards
        if (listing := _listing_from_card(card)) is not None
    ]
    if not listings:
        raise ScraperError("No usable listings on bazos.sk page")
    return listings


class BazosScraper:
    name = "bazos"

    def fetch(self, config: SearchConfig) -> list[Listing]:
        """Fetch up to config.pages pages, newest first, politely."""

        listings: list[Listing] = []
        for page in range(1, config.pages + 1):
            if page > 1 and config.delay_seconds > 0:
                time.sleep(config.delay_seconds)
            html = fetch_html(build_url(config, page), timeout=config.request_timeout)
            page_listings = parse_results_page(html)
            listings.extend(page_listings)
            if len(page_listings) < PAGE_SIZE:
                break  # last page
        return listings
