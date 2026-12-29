import json

import pytest

from app.scraper.base import ScraperError
from app.scraper.nehnutelnosti import build_url, parse_results_page
from app.config import SearchConfig


def _page(items: list[dict]) -> str:
    payload = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "SearchResultsPage",
                "description": f"1-{len(items)} inzerát z 846 v ponuke.",
                "mainEntity": {
                    "@type": "ItemList",
                    "numberOfItems": len(items),
                    "itemListElement": [
                        {"@type": "ListItem", "position": i + 1, "item": item}
                        for i, item in enumerate(items)
                    ],
                },
            }
        ],
    }
    return f'<html><head><script type="application/ld+json">{json.dumps(payload)}</script></head></html>'


def _item(**overrides) -> dict:
    base = {
        "@id": "https://www.nehnutelnosti.sk/#/schema/Product/JuABC123",
        "name": "Zariadený 2+1 byt, Bratislava-Ružinov",
        "category": "3 izbový byt",
        "description": "Kompletne zariadený 2+1 byt. Byt je voľný od 1. 2. 2027. Nájom 900 € + služby 100 €. Balkón.",
        "image": ["https://img.example.test/photo.jpg"],
        "url": "https://www.nehnutelnosti.sk/detail/JuABC123/zariadeny-2-1-byt",
        "priceSpecification": {"price": 900, "priceCurrency": "EUR"},
        "offers": {"price": "900", "priceCurrency": "EUR"},
        "floorSize": {"value": 72, "unitCode": "U+33A1"},
        "numberOfRooms": 3,
        "validFrom": "2026-12-29T01:00:00Z",
    }
    base.update(overrides)
    return base


def test_parse_results_page_extracts_fields():
    listings = parse_results_page(_page([_item()]))
    assert len(listings) == 1
    listing = listings[0]
    assert listing.id == "JuABC123"
    assert listing.price == 900
    assert listing.total_price == 1000
    assert listing.services == 100
    assert listing.area == 72
    assert listing.rooms == 3
    assert listing.layout_class == "primary"
    assert listing.layout_raw == "2+1"
    assert listing.furnished is True
    assert listing.district == "Ružinov"
    assert listing.available_from == "2027-02-01"
    assert listing.balcony is True


def test_parse_raises_when_all_items_unusable():
    item = _item()
    del item["url"]
    with pytest.raises(ScraperError):
        parse_results_page(_page([item]))


def test_parse_raises_without_json_ld():
    with pytest.raises(ScraperError):
        parse_results_page("<html><body>no data</body></html>")


def test_build_url_uses_price_cap_and_page():
    url = build_url(SearchConfig(max_price=1000), 2)
    assert "priceTo=1000" in url and "page=2" in url and "order=NEWEST" in url
