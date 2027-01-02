import pytest

from app.config import SearchConfig
from app.filters import passes_hard_filters
from app.scraper import topreality
from app.scraper.base import ScraperError
from app.scraper.topreality import (
    ToprealityScraper,
    build_url,
    detail_slug,
    parse_results_page,
)


def _card(**overrides):
    fields = {
        "id": "9481771",
        "slug": "herrys-na-prenajom-prijemne-zariadeny-2-izbovy-byt-s-balkonom",
        "title": "HERRYS – Na prenájom príjemne zariadený 2-izbový byt s balkónom v novostavbe Pod Vinicou",
        "price": "750,00 + 240,00 €",
        "currency": "€/mesiac",
        "area": "55 m<sup>2</sup>",
        "city": "Bratislava-Nové Mesto",
        "date": "1.1.2027",
        "category2": "2 izbový byt",
    }
    fields.update(overrides)
    return f"""
<div class="col-lg-12 item-col fire_items"
     data-ga4-container-item_id_generic="{fields['id']}"
     data-ga4-container-item_name="{fields['title']}"
     data-ga4-container-price="750"
     data-ga4-container-currency="{fields['currency']}"
     data-ga4-container-item_category2="{fields['category2']}">
  <div class="row estate" data-idinz="{fields['id']}">
    <div class="img-square-wrapper">
      <a href="https://www.topreality.sk/{fields['slug']}-r{fields['id']}.html">
        <img class="img-fluid lazyload" src="/images/topreality-blank-540.jpg"
             data-src="/topfoto/t/948/{fields['id']}-1-5.jpg?1798829852" alt="{fields['title']}"/>
      </a>
    </div>
    <div class="card-info">
      <h2 class="card-title"><a href="https://www.topreality.sk/{fields['slug']}-r{fields['id']}.html">{fields['title']}</a></h2>
      <div class="areas-location">
        <div class="location"><span class="location-address">Skalická, </span>
        <span class="location-city">{fields['city']}</span></div>
        <span class="areas"><span class="tooltip-area area-floor">
        <span class="value">{fields['area']}</span></span></span>
      </div>
      <div class="prices"><strong class="price">{fields['price']}<span class="pricePeriod"> / mesiac</span></strong></div>
      <ul class="links"><li class="date">{fields['date']}</li></ul>
    </div>
  </div>
</div>"""


def _page(*cards: str) -> str:
    return f"<html><body>{''.join(cards)}</body></html>"


def test_parse_rental_card_extracts_fields():
    item = parse_results_page(_page(_card()))[0]
    # Canonical id is the URL slug, shared with the Next.js format.
    assert item.id == "herrys-na-prenajom-prijemne-zariadeny-2-izbovy-byt-s-balkonom"
    assert item.source == "topreality"
    assert item.url.endswith("-r9481771.html")
    assert item.price == 750
    assert item.services == 240
    assert item.total_price == 990
    assert item.area == 55
    assert item.rooms == 2
    assert item.layout_class == "fallback"
    assert item.district == "Nové Mesto"
    assert item.city == "Bratislava"
    assert item.furnished is True
    assert item.balcony is True
    assert item.posted_at == "2027-01-01"
    assert item.image_url == (
        "https://www.topreality.sk/topfoto/t/948/9481771-1-5.jpg?1798829852"
    )
    kept, reason = passes_hard_filters(item, SearchConfig())
    assert kept, reason


def test_parse_skips_sales_and_empty_page_is_not_error():
    sale = _card(id="9482356", currency="EUR", price="156 900 €")
    assert parse_results_page(_page(sale)) == []
    assert [item.id for item in parse_results_page(_page(_card(), sale))] == [
        "herrys-na-prenajom-prijemne-zariadeny-2-izbovy-byt-s-balkonom"
    ]


def test_legacy_and_new_format_of_same_ad_share_an_id():
    # The Fialová flat: legacy id 9445519 vs Next.js token JuSIy8A0MBJ,
    # same slug, different price basis. One canonical slug id, so the
    # store key survives whichever generation the site serves.
    legacy = parse_results_page(_page(_card(
        id="9445519",
        slug="prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova",
        title="PRENÁJOM | Priestranný 2-izbový byt s balkónom, klimatizáciou a garážovým státím– Slnečnice, Fialová",
        price="800,00 €",
        currency="€/mesiac",
        area="59 m<sup>2</sup>",
        city="Bratislava-Petržalka",
        category2="2 izbový byt",
    )))[0]
    new = parse_results_page(_page(_new_card(
        id="JuSIy8A0MBJ",
        slug="prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova",
        title="PRENÁJOM | Priestranný 2-izbový byt s balkónom, klimatizáciou a garážovým státím– Slnečnice, Fialová",
        price="800 €/mes.",
        area="59",
        location="Fialová, Bratislava-Petržalka",
        category="2 izbový byt",
        description="2-izbový byt 59 m2, balkón, klimatizácia.",
    )))[0]
    assert legacy.key == new.key == (
        "topreality:prenajom-priestranny-2-izbovy-byt-s-balkonom-"
        "klimatizaciou-a-garazovym-statim-slnecnice-fialova"
    )


def test_detail_slug_variants():
    assert detail_slug(
        "https://www.topreality.sk/prenajom-byt-r9445519.html") == "prenajom-byt"
    assert detail_slug(
        "https://www.topreality.sk/prenajom-byt-r9445519.html?_v=1") == "prenajom-byt"
    assert detail_slug(
        "https://www.topreality.sk/detail/prenajom-byt/JuSIy8A0MBJ/") == "prenajom-byt"
    assert detail_slug(
        "https://www.topreality.sk/detail/prenajom-byt/JuSIy8A0MBJ") == "prenajom-byt"
    # A slug may itself contain a "-r" segment; only the trailing
    # "-r<digits>.html" is the id suffix.
    assert detail_slug(
        "https://www.topreality.sk/byt-na-prenajom-r2-r12345.html") == "byt-na-prenajom-r2"
    assert detail_slug("https://www.topreality.sk/") is None
    assert detail_slug(
        "https://www.topreality.sk/bratislava/byty/2-izbovy-byt/prenajom/") is None
    assert detail_slug("https://www.topreality.sk/detail/") is None
    assert detail_slug("https://www.topreality.sk/detail//AbC123/") is None


def test_legacy_card_slug_wins_over_data_idinz_and_ga4_ids():
    # The URL slug is canonical even when the GA4 / data-idinz ids
    # disagree with the URL suffix.
    card = _card().replace(
        'data-ga4-container-item_id_generic="9481771"',
        'data-ga4-container-item_id_generic="111"',
    ).replace('data-idinz="9481771"', 'data-idinz="222"')
    assert parse_results_page(_page(card))[0].id == (
        "herrys-na-prenajom-prijemne-zariadeny-2-izbovy-byt-s-balkonom"
    )


def test_new_card_falls_back_to_token_when_slug_segment_is_empty():
    item = parse_results_page(_page(_new_card(slug="")))[0]
    assert item.id == "JuZ1R-ezuzQ"


def test_parse_raises_without_cards():
    with pytest.raises(ScraperError):
        parse_results_page("<html><body>no listings</body></html>")


def _new_card(**overrides):
    fields = {
        "id": "JuZ1R-ezuzQ",
        "slug": "herrys-na-prenajom-velkometrazny-4-izbovy-byt",
        "title": "HERRYS - Na prenájom veľkometrážny 4-izbový byt s balkónom",
        "price": "3 200 €/mes.",
        "area": "146",
        "location": "Hlaváčiková, Bratislava-Karlova Ves, okres Bratislava IV",
        "category": "4 izbový byt",
        "date": "1.1.2027",
        "description": (
            "Realitná kancelária HERRYS ponúka na prenájom priestranný "
            "4-izbový byt. Byt je voľný ihneď a prenajíma sa zariadený."
        ),
    }
    fields.update(overrides)
    area = f"<span class='shrink-0'>{fields['area']} m²</span>" if fields["area"] else ""
    return f"""
<article class="group" aria-labelledby="advertisement-title-{fields['id']}-trsk">
  <div><img src="https://img.unitedclassifieds.sk/foto/{fields['id']}-1.jpg"
            alt="{fields['title']} - fotka 1"/></div>
  <div class="text-lg">{fields['price']}</div>
  <h2><a href="/detail/{fields['slug']}/{fields['id']}/">{fields['title']}</a></h2>
  <span class="block">{fields['location']}</span>
  <span class="truncate">{fields['category']}</span>
  {area}
  <p class="mt-3">{fields['description']}</p>
  <span class="shrink-0">{fields['date']}</span>
</article>"""


def test_parse_new_format_card_extracts_fields():
    item = parse_results_page(_page(_new_card()))[0]
    assert item.id == "herrys-na-prenajom-velkometrazny-4-izbovy-byt"
    assert item.source == "topreality"
    assert item.url == (
        "https://www.topreality.sk/detail/"
        "herrys-na-prenajom-velkometrazny-4-izbovy-byt/JuZ1R-ezuzQ/"
    )
    assert item.price == 3200
    assert item.area == 146
    assert item.rooms == 4
    assert item.layout_class == "primary"
    assert item.city == "Bratislava"
    assert item.district == "Karlova Ves"
    assert item.posted_at == "2027-01-01"
    assert item.available_immediately is True
    assert item.furnished is True
    assert item.balcony is True
    assert item.image_url == "https://img.unitedclassifieds.sk/foto/JuZ1R-ezuzQ-1.jpg"


def test_parse_new_format_plain_price_kept_only_for_rentals():
    # Some new-format rentals show a bare "€" price (no "/mes.").
    rental = _new_card(id="abc123", price="2 200 €")
    assert [item.id for item in parse_results_page(_page(rental))] == [
        "herrys-na-prenajom-velkometrazny-4-izbovy-byt"
    ]
    sale = _new_card(
        id="sale1", price="156 900 €", description="Na predaj 4-izbový byt."
    )
    assert parse_results_page(_page(sale)) == []


def test_parse_new_format_missing_area_and_sale_page_is_not_error():
    item = parse_results_page(_page(_new_card(area=None)))[0]
    assert item.area is None
    assert item.rooms == 4


def test_fetch_keeps_earlier_room_types_when_a_later_page_fails(monkeypatch):
    def fake_fetch_html(url, timeout=30):
        if "2-izbovy-byt" in url:
            return _page(_card())
        raise ScraperError(f"Failed to fetch {url}")

    monkeypatch.setattr(topreality, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(topreality.time, "sleep", lambda *_args: None)
    listings = ToprealityScraper().fetch(SearchConfig(pages=1, delay_seconds=0))
    assert [item.id for item in listings] == [
        "herrys-na-prenajom-prijemne-zariadeny-2-izbovy-byt-s-balkonom"
    ]


def test_fetch_raises_only_when_no_page_succeeds(monkeypatch):
    def boom(url, timeout=30):
        raise ScraperError(f"Failed to fetch {url}")

    monkeypatch.setattr(topreality, "fetch_html", boom)
    monkeypatch.setattr(topreality.time, "sleep", lambda *_args: None)
    with pytest.raises(ScraperError):
        ToprealityScraper().fetch(SearchConfig(pages=1, delay_seconds=0))


def test_fetch_stops_room_type_on_duplicate_only_page(monkeypatch):
    calls = []

    def fake_fetch_html(url, timeout=30):
        calls.append(url)
        return _page(_card())

    monkeypatch.setattr(topreality, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(topreality.time, "sleep", lambda *_args: None)
    listings = ToprealityScraper().fetch(SearchConfig(pages=2, delay_seconds=0))
    # Page 2 repeats page 1's card, so the duplicate is dropped and
    # each room type stops after that page.
    assert len(calls) == 2 * len(topreality.ROOM_TYPES)
    assert len(listings) == len(topreality.ROOM_TYPES)


def test_build_url_first_and_second_page():
    cfg = SearchConfig()
    assert build_url(cfg, 1, "2-izbovy-byt") == (
        "https://www.topreality.sk/bratislava/byty/2-izbovy-byt/prenajom/"
    )
    assert build_url(cfg, 2, "3-izbovy-byt") == (
        "https://www.topreality.sk/bratislava/byty/3-izbovy-byt/prenajom2.html"
    )
