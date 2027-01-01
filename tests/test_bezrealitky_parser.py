import json

import pytest

from app.config import SearchConfig
from app.filters import passes_hard_filters
from app.scraper.base import ScraperError
from app.scraper.bezrealitky import build_url, parse_results_page


def _image(image_id, advert_id):
    return {
        "__typename": "Image",
        "id": str(image_id),
        "url({\"filter\":\"RECORD_THUMB\"})": (
            f"https://api.bezrealitky.cz/media/cache/record_thumb/data/images/"
            f"advert/{advert_id}/{image_id}-thumb.jpg"
        ),
        "url({\"filter\":\"RECORD_MAIN\"})": (
            f"https://api.bezrealitky.cz/media/cache/record_main/data/images/"
            f"advert/{advert_id}/{image_id}-main.jpg"
        ),
    }


def _advert(**overrides):
    advert = {
        "__typename": "Advert",
        "id": "1103552",
        "uri": "1103552-nabidka-pronajem-bytu-zellova",
        "active": True,
        "estateType": "BYT",
        "offerType": "PRONAJEM",
        "disposition": "DISP_2_1",
        "imageAltText({\"locale\":\"SK\"})": "Prenájom bytu 2+1, 60 m², Žellova, ",
        "mainImage": {"__ref": "Image:28814109"},
        "publicImages({\"limit\":3})": [
            {"__ref": "Image:28814109"},
            {"__ref": "Image:28814110"},
        ],
        "address({\"locale\":\"SK\"})": "Žellova, Bratislava - Nivy, Bratislavský kraj",
        "surface": 60,
        "tags({\"locale\":\"SK\"})": ["Vybavené", "Balkón 4,2 m²", "Výťah", "Parkovanie"],
        "price": 750,
        "charges": 240,
        "roommate": False,
        "shortTerm": False,
    }
    advert.update(overrides)
    return advert


def _page(*adverts, extra_cache=None):
    cache = {
        "ROOT_QUERY": {
            # Main query: picked over the discountedOnly / similar ones.
            'listAdverts({"limit":15,"offerType":["PRONAJEM"],"offset":0})': {
                "__typename": "AdvertList",
                "list": [{"__ref": f"Advert:{a['id']}"} for a in adverts],
                "totalCount": len(adverts),
            },
            'listAdverts({"discountedOnly":true,"limit":3})': {
                "__typename": "AdvertList",
                "list": [{"__ref": f"Advert:{adverts[0]['id']}"}] if adverts else [],
            },
            'listSimilarAdverts({"limit":15,"offset":0})': {
                "__typename": "AdvertList",
                "list": [],
            },
        },
        "Image:28814109": _image(28814109, 1103552),
        "Image:28814110": _image(28814110, 1103552),
    }
    for advert in adverts:
        cache[f"Advert:{advert['id']}"] = advert
    if extra_cache:
        cache.update(extra_cache)
    payload = {"props": {"pageProps": {"apolloCache": cache}}}
    return (
        "<html><head>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        "</head><body></body></html>"
    )


def test_parse_advert_extracts_fields():
    item = parse_results_page(_page(_advert()))[0]
    assert item.id == "1103552"
    assert item.source == "bezrealitky"
    assert item.url == (
        "https://www.bezrealitky.sk/nehnutelnosti-byty-domy/"
        "1103552-nabidka-pronajem-bytu-zellova"
    )
    assert item.title == "Prenájom bytu 2+1, 60 m², Žellova"
    assert item.price == 750
    assert item.services == 240
    assert item.total_price == 990
    assert item.area == 60
    assert item.layout_class == "primary"
    assert item.layout_raw == "2+1"
    assert item.rooms == 3
    assert item.district == "Nivy"
    assert item.city == "Bratislava"
    assert item.furnished is True
    assert item.balcony is True
    assert item.elevator is True
    assert item.parking is True
    # RECORD_MAIN preferred over RECORD_THUMB.
    assert item.image_url.endswith("/28814109-main.jpg")
    assert len(item.image_urls) == 2


def test_parse_disposition_classes():
    items = parse_results_page(_page(
        _advert(id="1", uri="1-a", disposition="DISP_1_IZB", price=600, charges=200),
        _advert(id="2", uri="2-b", disposition="DISP_2_KK", price=700, charges=200),
        _advert(id="3", uri="3-c", disposition="GARSONIERA", price=500, charges=150),
        _advert(id="4", uri="4-d", disposition="DISP_4_KK", price=900, charges=200),
    ))
    by_id = {item.id: item for item in items}
    assert by_id["1"].layout_class == "excluded"
    assert by_id["2"].layout_class == "fallback" and by_id["2"].layout_raw == "2+kk"
    assert by_id["3"].layout_class == "excluded" and by_id["3"].layout_raw == "garsonka"
    assert by_id["4"].layout_class == "primary" and by_id["4"].layout_raw == "4+kk"


def test_parse_skips_inactive_and_passes_hard_filters():
    item = parse_results_page(_page(_advert()))[0]
    kept, reason = passes_hard_filters(item, SearchConfig())
    assert kept, reason
    excluded = parse_results_page(_page(_advert(disposition="DISP_1_IZB")))[0]
    kept, _ = passes_hard_filters(excluded, SearchConfig())
    assert not kept
    assert parse_results_page(_page(_advert(), _advert(id="9", uri="9-x", active=False))) == [
        parse_results_page(_page(_advert()))[0]
    ]


def test_parse_raises_without_next_data():
    with pytest.raises(ScraperError):
        parse_results_page("<html><body>no listings</body></html>")


def test_build_url_first_and_second_page():
    cfg = SearchConfig()
    assert build_url(cfg, 1) == "https://www.bezrealitky.sk/vypis/ponuka-prenajom/byt/bratislava"
    assert build_url(cfg, 2) == "https://www.bezrealitky.sk/vypis/ponuka-prenajom/byt/bratislava?page=2"
