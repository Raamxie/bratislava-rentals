import json

import pytest

from app.config import SearchConfig
from app.scraper.base import ScraperError
from app.scraper.reality import build_url, parse_results_page


def _item(**overrides) -> dict:
    base = {
        "@type": ["Product", "SingleFamilyResidence"],
        "name": "2-izbový byt, Bratislava-Karlova Ves",
        "description": "Zariadený 2+1 byt s balkóno\nDruhá riadka: voľný od 1. 2. 2027.",
        "url": "https://www.reality.sk/byty/prenajom-2-izbovy-byt-karlova-ves/JuyE22syhX3/",
        "image": "https://img.example.sk/foto.jpg?st=abc&amp;ts=1",
        "offers": [{"@type": "Offer", "price": 700, "priceCurrency": "EUR"}],
        "floorSize": {"@type": "QuantitativeValue", "value": 57, "unitText": "sqm"},
        "address": {"@type": "PostalAddress", "name": "Reality Bratislava-Karlova Ves"},
        "amenityFeature": [
            {"@type": "LocationFeatureSpecification", "name": "Úžitková plocha", "value": "57"},
            {"@type": "LocationFeatureSpecification", "name": "Počet izieb / miestností", "value": "2"},
            {"@type": "LocationFeatureSpecification", "name": "Cena vrátane energií", "value": "Nie"},
            {"@type": "LocationFeatureSpecification", "name": "Energie", "value": "200"},
            {"@type": "LocationFeatureSpecification", "name": "Vybavenie", "value": "Balkón, Pivnica, Výťah"},
            {"@type": "LocationFeatureSpecification", "name": "Zariadenie", "value": "Zariadené kompletne"},
        ],
    }
    base.update(overrides)
    return base


def _page(items: list[dict], dates: list[str] | None = None) -> str:
    payload = {
        "@context": "https://schema.org",
        "@type": ["Place", "ItemList"],
        "name": "Byty na prenájom okres Bratislava IV",
        "numberOfItems": len(items),
        "itemListElement": [
            {"@type": "ListItem", "position": str(i + 1), "mainEntity": item}
            for i, item in enumerate(items)
        ],
    }
    dumped = json.dumps(payload, ensure_ascii=False)
    # reality.sk emits raw newlines inside description strings; strict
    # json.loads rejects that, so inject one into the first description.
    dumped = dumped.replace("\\nDruhá", "\nDruhá", 1)
    breadcrumb = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "item": "https://www.reality.sk/"},
            ],
        }
    )
    dates_html = "".join(
        f'<span class="offer-date">Publikované: {d}</span>'
        f'<span class="offer-date">Aktualizované: {d}</span>'
        for d in (dates if dates is not None else ["09.12.2026"] * len(items))
    )
    return (
        f"<html><head>"
        f'<script type="application/ld+json">{breadcrumb}</script>'
        f'<script type="application/ld+json">{dumped}</script>'
        f"</head><body>{dates_html}</body></html>"
    )


def test_build_url_uses_page_param():
    assert build_url(SearchConfig(), 2) == (
        "https://www.reality.sk/byty/bratislava/prenajom/?page=2"
    )


def test_parse_extracts_fields_with_raw_newline_description():
    listings = parse_results_page(_page([_item()]))
    assert len(listings) == 1
    listing = listings[0]
    assert listing.source == "reality"
    assert listing.id == "JuyE22syhX3"
    assert listing.price == 700
    # "Nie" + Energie 200 -> all-in price directly, no text heuristic needed.
    assert listing.total_price == 900
    assert listing.services == 200
    assert listing.area == 57
    assert listing.rooms == 2
    assert listing.layout_class == "primary"
    assert listing.layout_raw == "2+1"
    assert listing.district == "Karlova Ves"
    assert listing.furnished is True
    assert listing.posted_at == "2026-12-09"
    assert listing.balcony is True
    assert listing.elevator is True
    assert listing.parking is False
    assert listing.image_url == "https://img.example.sk/foto.jpg?st=abc&ts=1"
    assert listing.available_from == "2027-02-01"


def test_energy_included_means_total_equals_price():
    item = _item()
    for feature in item["amenityFeature"]:
        if feature["name"] == "Cena vrátane energií":
            feature["value"] = "Áno"
    listing = parse_results_page(_page([item]))[0]
    assert listing.total_price == 700
    assert listing.services is None


def test_furnished_falls_back_to_text_when_amenity_absent():
    item = _item(description="Nezariadený 3-izbový byt, voľný ihneď.")
    item["amenityFeature"] = [
        f for f in item["amenityFeature"]
        if f["name"] not in ("Zariadenie", "Energie", "Cena vrátane energií", "Počet izieb / miestností")
    ]
    listing = parse_results_page(_page([item]))[0]
    assert listing.furnished is False
    assert listing.total_price is None
    assert listing.layout_class == "primary"  # 3 rooms via "3-izbový" text


def test_posted_at_none_when_date_count_mismatches():
    listings = parse_results_page(_page([_item(), _item()], dates=["09.12.2026"]))
    assert len(listings) == 2
    assert all(listing.posted_at is None for listing in listings)


def test_parse_raises_when_no_itemlist_with_mainentity():
    page = (
        '<script type="application/ld+json">'
        + json.dumps({"@type": "BreadcrumbList", "itemListElement": []})
        + "</script>"
    )
    with pytest.raises(ScraperError):
        parse_results_page(page)
