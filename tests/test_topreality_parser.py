import pytest

from app.config import SearchConfig
from app.filters import passes_hard_filters
from app.scraper.base import ScraperError
from app.scraper.topreality import build_url, parse_results_page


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
    assert item.id == "9481771"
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
    assert [item.id for item in parse_results_page(_page(_card(), sale))] == ["9481771"]


def test_parse_raises_without_cards():
    with pytest.raises(ScraperError):
        parse_results_page("<html><body>no listings</body></html>")


def test_build_url_first_and_second_page():
    cfg = SearchConfig()
    assert build_url(cfg, 1, "2-izbovy-byt") == (
        "https://www.topreality.sk/bratislava/byty/2-izbovy-byt/prenajom/"
    )
    assert build_url(cfg, 2, "3-izbovy-byt") == (
        "https://www.topreality.sk/bratislava/byty/3-izbovy-byt/prenajom2.html"
    )
