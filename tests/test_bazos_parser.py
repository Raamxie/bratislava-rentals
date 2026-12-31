import pytest

from app.config import SearchConfig
from app.filters import passes_hard_filters
from app.scraper.base import ScraperError
from app.scraper.bazos import build_url, parse_results_page


def _card(**overrides) -> str:
    fields = {
        "id": "198797199",
        "slug": "prenajom-3-izboveho-bytu-s-velkou-loggiou-bratislava-karl",
        "title": "Prenájom 3-izbového bytu s veľkou loggiou – Bratislava, Karlova Ves",
        "date": "29.12. 2026",
        "popis": (
            "Prenájom 3-izbového bytu s veľkou loggiou – Bratislava, Karlova Ves, Segnerova\n\n"
            "Výmera: 79,48 m2. Byt sa prenajíma kompletne zariadený, s výťahom.\n"
            "Voľný od 1. 2. 2027. Cena prenájmu: 640 € + 235 € energie vrátane internetu."
        ),
        "price": "640 €",
        "location": "Bratislava<br>841 04",
    }
    fields.update(overrides)
    return f"""
<div class="inzeraty inzeratyflex">
<div class="inzeratynadpis">
<a href="/inzerat/{fields['id']}/{fields['slug']}.php">
<img src="https://www.bazos.sk/img/1t/199/{fields['id']}.jpg" class="obrazek" alt="{fields['title']}">
</a>
<h2 class=nadpis><a href="/inzerat/{fields['id']}/{fields['slug']}.php">{fields['title']}</a></h2>
<span class=velikost10> - [ {fields['date']} ]</span><br>
<div class=popis>{fields['popis']}</div><br><br>
</div>
<div class="inzeratycena"><b><span translate="no"> {fields['price']}</span></b></div>
<div class="inzeratylok">{fields['location']}</div>
<div class="inzeratyview">698 x</div>
</div>"""


def _page(*cards: str) -> str:
    return f"<html><body>{''.join(cards)}</body></html>"


def test_parse_card_extracts_fields():
    listings = parse_results_page(_page(_card()))
    assert len(listings) == 1
    item = listings[0]
    assert item.id == "198797199"
    assert item.source == "bazos"
    assert item.price == 640
    assert item.total_price == 875
    assert item.services == 235
    assert item.area == 79.48
    assert item.layout_class == "primary"
    assert item.district == "Karlova Ves"
    assert item.furnished is True
    assert item.available_from == "2027-02-01"
    assert item.posted_at == "2026-12-29"
    # Detail pages live on reality.bazos.sk; the www host returns 404.
    assert item.url == "https://reality.bazos.sk/inzerat/198797199/prenajom-3-izboveho-bytu-s-velkou-loggiou-bratislava-karl.php"
    assert item.image_url.endswith("198797199.jpg")


def test_parse_card_extracts_city_from_location_element():
    item = parse_results_page(_page(_card()))[0]
    assert item.city == "Bratislava"
    # A 25 km radius town: the city is kept on the listing so the
    # hard-filter city gate can drop it (title alone is not trusted).
    foreign = parse_results_page(_page(_card(
        id="222", slug="byt-senec", title="PRIESTRANNÝ 3 izbový byt Senec Sokolská",
        location="Senec<br>902 01", price="750 €",
    )))[0]
    assert foreign.city == "Senec"
    kept, reason = passes_hard_filters(foreign, SearchConfig())
    assert not kept and "not Bratislava" in reason


def test_parse_multiple_cards_and_skip_broken():
    listings = parse_results_page(
        _page(_card(), _card(id="111", slug="x", price="490 €"), "<div class='inzeraty inzeratyflex'></div>")
    )
    assert [item.id for item in listings] == ["198797199", "111"]


def test_parse_raises_without_cards():
    with pytest.raises(ScraperError):
        parse_results_page("<html><body>no listings</body></html>")


def test_build_url_first_and_second_page():
    cfg = SearchConfig(max_price=1000)
    assert build_url(cfg, 1).startswith("https://reality.bazos.sk/prenajmu/byt/?")
    assert "cenado=1000" in build_url(cfg, 1) and "hlokalita=Bratislava" in build_url(cfg, 1)
    assert build_url(cfg, 2).startswith("https://reality.bazos.sk/prenajmu/byt/40/?")
