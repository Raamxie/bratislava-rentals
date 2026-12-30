import pytest

from app.config import SearchConfig
from app.scraper import bazos
from app.scraper.base import ScraperError
from app.scraper.bazos import (
    enrich_with_detail,
    fetch_detail,
    parse_results_page,
)


def _truncated_card() -> str:
    """A card whose popis snippet is cut off before price/availability."""

    return """
<div class="inzeraty inzeratyflex">
<div class="inzeratynadpis">
<a href="/inzerat/198797199/prenajom-3-izboveho-bytu-batislava-karlova.php">
<img src="https://www.bazos.sk/img/1t/199/198797199.jpg" class="obrazek" alt="x">
</a>
<h2 class=nadpis><a href="/inzerat/198797199/prenajom-3-izboveho-bytu-batislava-karlova.php">Prenájom 3-izbového bytu – Bratislava, Karlova Ves</a></h2>
<span class=velikost10> - [ 29.12. 2026 ]</span><br>
<div class=popis>Prenájom 3-izbového bytu – Bratislava, Karlova Ves, Segnerova ...</div><br><br>
</div>
<div class="inzeratycena"><b><span translate="no"> 640 €</span></b></div>
<div class="inzeratylok">Bratislava<br>841 04</div>
<div class="inzeratyview">698 x</div>
</div>"""


def _detail_page(full_text: str) -> str:
    """Detail page: main ad in popisdetail, plus a decoy related ad."""

    return f"""
<html><body>
<div class="inzeratydetnadpis">Prenájom 3-izbového bytu – Bratislava, Karlova Ves - [29.12. 2026]</div>
<div class="popisdetail">{full_text}</div>
<div class="inzeraty inzeratyflex">
<div class="inzeratynadpis">Some related ad</div>
<div class="popis">Related snippet ...</div>
<div class="inzeratycena">990 €</div>
</div>
</body></html>"""


FULL_TEXT = (
    "Prenájom 3-izbového bytu – Bratislava, Karlova Ves, Segnerova\n\n"
    "Výmera: 79,48 m2. Byt sa prenajíma kompletne zariadený, s výťahom a balkóno\n"
    "Voľný od 1. 2. 2027. Cena prenájmu: 640 € + 235 € energie vrátane internetu."
)


def _card_listing():
    return parse_results_page(f"<html><body>{_truncated_card()}</body></html>")[0]


def test_card_listing_is_missing_rich_fields_before_enrichment():
    listing = _card_listing()
    assert listing.total_price is None
    assert listing.available_from is None
    assert listing.availability_unknown is True
    assert listing.area is None


def test_enrich_with_detail_recovers_fields_from_full_text():
    enriched = enrich_with_detail(_detail_page(FULL_TEXT), _card_listing())
    assert enriched.total_price == 875
    assert enriched.services == 235
    assert enriched.available_from == "2027-02-01"
    assert enriched.availability_unknown is False
    assert enriched.area == 79.48
    assert enriched.district == "Karlova Ves"
    assert enriched.furnished is True
    assert enriched.balcony is True
    assert enriched.elevator is True
    assert enriched.description == FULL_TEXT
    # Card-sourced fields are untouched (detail inzeratycena is a related ad).
    assert enriched.id == "198797199"
    assert enriched.price == 640
    assert enriched.posted_at == "2026-12-29"
    assert enriched.url.startswith("https://reality.bazos.sk/inzerat/198797199/")


def test_enrich_with_detail_without_popisdetail_keeps_listing():
    listing = _card_listing()
    assert enrich_with_detail("<html><body>no detail</body></html>", listing) is listing


def test_fetch_detail_falls_back_to_card_on_fetch_error(monkeypatch):
    listing = _card_listing()

    def boom(url, timeout=30):
        raise ScraperError("Failed to fetch")

    monkeypatch.setattr(bazos, "fetch_html", boom)
    assert fetch_detail(listing, SearchConfig()) is listing


def test_fetch_detail_enriches_via_fetch_html(monkeypatch):
    listing = _card_listing()
    monkeypatch.setattr(bazos, "fetch_html", lambda url, timeout=30: _detail_page(FULL_TEXT))
    enriched = fetch_detail(listing, SearchConfig())
    assert enriched.total_price == 875
    assert enriched.available_from == "2027-02-01"


def _detail_page_with_gallery(full_text: str) -> str:
    """Detail page whose gallery mixes thumbnails/full links + a related ad."""

    return f"""
<html><body>
<div class="popisdetail">{full_text}</div>
<img src="https://www.bazos.sk/img/1/199/198797199.jpg?t=1798450239" alt="main">
<img src="https://www.bazos.sk/img/2t/199/198797199.jpg?t=1798450239" alt="second thumb">
<img src="https://www.bazos.sk/img/3t/199/198797199.jpg?t=1798450239" alt="third thumb">
<img src="https://www.bazos.sk/img/1t/707/198702707.jpg" alt="related ad">
</body></html>"""


def test_card_listing_image_urls_hold_the_thumbnail():
    listing = _card_listing()
    assert listing.image_urls == ["https://www.bazos.sk/img/1t/199/198797199.jpg"]


def test_enrich_with_detail_upgrades_gallery_to_full_size():
    enriched = enrich_with_detail(
        _detail_page_with_gallery(FULL_TEXT), _card_listing()
    )
    assert enriched.image_urls == [
        "https://www.bazos.sk/img/1/199/198797199.jpg?t=1798450239",
        "https://www.bazos.sk/img/2/199/198797199.jpg?t=1798450239",
        "https://www.bazos.sk/img/3/199/198797199.jpg?t=1798450239",
    ]
    assert enriched.image_url == enriched.image_urls[0]
    assert enriched.total_price == 875  # text enrichment still happens


def test_enrich_with_detail_gallery_without_popisdetail():
    listing = _card_listing()
    enriched = enrich_with_detail(
        _detail_page_with_gallery(""), listing
    )
    assert enriched is not listing
    assert len(enriched.image_urls) == 3
    assert enriched.description == listing.description
