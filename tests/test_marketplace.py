"""Offline tests for app.marketplace parsing (no browser)."""

import json

from app.marketplace import (
    MARKETPLACE_RADIUS_KM,
    MARKETPLACE_SORT,
    RawMarketplaceItem,
    apply_gallery,
    apply_location,
    build_marketplace_search_url,
    galleries_from_html,
    is_foreign_location_item,
    locations_from_html,
    marketplace_item_to_listing,
    merge_marketplace_items,
    parse_marketplace_body,
)


def test_search_url_is_bratislava_anchored_newest_first():
    # Live-probed 2026-12-31: the slug locks location_id, radius
    # renders as "Within 15 km" and sortBy echoes creation_time_descend.
    assert build_marketplace_search_url() == (
        "https://www.facebook.com/marketplace/bratislava/search/"
        "?query=pren%C3%A1jom+bytu+Bratislava&radius=15"
        "&sortBy=creation_time_descend"
    )
    assert MARKETPLACE_RADIUS_KM == 15
    assert MARKETPLACE_SORT == "creation_time_descend"


def test_search_url_overrides_and_no_location_query():
    url = build_marketplace_search_url("prenájom bytu", radius=20, sort="distance_ascend")
    assert "/marketplace/bratislava/search/" in url
    assert "radius=20" in url and "sortBy=distance_ascend" in url
    assert "112464962113189" not in url and "locationQuery" not in url
    # Empty sort omits the parameter rather than sending sortBy=.
    assert "sortBy" not in build_marketplace_search_url(sort="")


def _listing_node(listing_id, title, amount, city, *, state="BL", detailed=False,
                  creation_time=None, photo=True, listing_photos=()):
    geocode = {"city": city, "state": state}
    node = {
        "id": str(listing_id),
        "marketplace_listing_title": title,
        "listing_price": {"formatted_amount": f"€{amount:g}", "amount": f"{amount:.2f}"},
        "location": {"reverse_geocode_detailed": geocode} if detailed
        else {"reverse_geocode": geocode},
        "marketplace_listing_category_id": "1468271819871448",
    }
    if creation_time is not None:
        node["creation_time"] = creation_time
    if photo:
        node["primary_listing_photo"] = {
            "image": {"uri": f"https://scontent.example.com/{listing_id}.jpg?x=1"}
        }
    if listing_photos:
        node["listing_photos"] = [
            {"__typename": "ProductImage",
             "image": {"uri": uri, "width": 960, "height": 720}}
            for uri in listing_photos
        ]
    return node


def _ndjson(*payloads):
    return "\n".join(json.dumps(p, ensure_ascii=False) for p in payloads)


def test_parse_dedupes_and_extracts_fields():
    body = _ndjson(
        {"data": {"node": {"listing": _listing_node(
            1514326673275002,
            "Ponúkam na prenájom 2-izbový v Bratislave, Podunajské Biskupice",
            780.0, "Bratislava", creation_time=1784649468)}}},
        # Same id again (second batch) — must not duplicate.
        {"data": {"node": {"listing": _listing_node(
            1514326673275002,
            "Ponúkam na prenájom 2-izbový v Bratislave, Podunajské Biskupice",
            780.0, "Bratislava")}}},
        {"data": {"node": {"listing": _listing_node(
            935682576143120, "3-izbový byt, prenájom, Ružová dolina, Ružinov",
            810.0, "Bratislava")}}},
    )
    items = parse_marketplace_body(body)
    assert len(items) == 2
    first = items[0]
    assert first.listing_id == "1514326673275002"
    assert first.price == 780.0
    assert first.city == "Bratislava"
    assert first.image_url.startswith("https://scontent.example.com/")
    assert first.posted_at == "2026-07-21T15:57:48+00:00"


def test_parse_collects_listing_photos_on_node():
    body = _ndjson({"data": {"node": {"listing": _listing_node(
        555, "2-izbový byt, prenájom, Ružinov, Bratislava", 700.0, "Bratislava",
        listing_photos=[
            "https://scontent.example.com/555.jpg?x=1",  # primary again
            "https://scontent.example.com/555_2.jpg",
            "https://scontent.example.com/555_3.jpg",
        ])}}})
    (item,) = parse_marketplace_body(body)
    assert item.image_url == "https://scontent.example.com/555.jpg?x=1"
    assert item.image_urls == [
        "https://scontent.example.com/555.jpg?x=1",
        "https://scontent.example.com/555_2.jpg",
        "https://scontent.example.com/555_3.jpg",
    ]


def test_parse_attaches_separate_listing_photos_node():
    # Detail-page shape (captured from item 4304683253089888): the full
    # gallery sits on a bare node with the same id, no title/price.
    gallery_node = {
        "__typename": "GroupCommerceProductItem", "id": "666", "is_hidden": False,
        "listing_photos": [
            {"__typename": "ProductImage",
             "image": {"uri": f"https://scontent.example.com/666_{n}.jpg",
                       "width": 960, "height": 720}}
            for n in range(1, 6)
        ],
        "pre_recorded_videos": [],
    }
    body = _ndjson(
        {"data": {"node": {"listing": _listing_node(
            666, "3-izbový byt, prenájom, Ružinov, Bratislava", 750.0, "Bratislava")}}},
        {"data": {"node": gallery_node}},
    )
    (item,) = parse_marketplace_body(body)
    assert item.image_urls[0] == "https://scontent.example.com/666.jpg?x=1"  # primary first
    assert item.image_urls[1:] == [
        f"https://scontent.example.com/666_{n}.jpg" for n in range(1, 6)
    ]


def test_to_listing_carries_photo_gallery():
    item = RawMarketplaceItem(
        listing_id="935682576143120",
        title="3-izbový byt, balkón, prenájom, Ružová dolina, Bratislava - Ružinov",
        price=810.0, city="Bratislava",
        image_url="https://scontent.example.com/x.jpg",
        image_urls=["https://scontent.example.com/x.jpg",
                    "https://scontent.example.com/y.jpg"],
    )
    listing = marketplace_item_to_listing(item)
    assert listing is not None
    assert listing.image_urls == ["https://scontent.example.com/x.jpg",
                                 "https://scontent.example.com/y.jpg"]


def test_galleries_from_html_reads_detail_page():
    payload = {"data": {"viewer": {"target": {
        "__typename": "GroupCommerceProductItem", "id": "888", "is_hidden": False,
        "listing_photos": [
            {"__typename": "ProductImage",
             "image": {"uri": f"https://scontent.example.com/888_{n}.jpg",
                       "width": 960, "height": 720}}
            for n in range(1, 4)
        ],
    }}}}
    html = (
        '<html><head><script type="application/json">'
        + json.dumps(payload)
        + "</script></head></html>"
    )
    assert galleries_from_html(html) == {
        "888": [f"https://scontent.example.com/888_{n}.jpg" for n in range(1, 4)]
    }


def test_apply_gallery_unions_and_keeps_primary_first():
    item = RawMarketplaceItem(
        listing_id="888", title="2-izbový byt, prenájom, Bratislava",
        price=700.0, image_url="https://scontent.example.com/primary.jpg",
        image_urls=["https://scontent.example.com/primary.jpg"],
    )
    apply_gallery(item, {"888": [
        "https://scontent.example.com/primary.jpg",
        "https://scontent.example.com/888_2.jpg",
    ]})
    assert item.image_urls == [
        "https://scontent.example.com/primary.jpg",
        "https://scontent.example.com/888_2.jpg",
    ]
    assert item.image_url == "https://scontent.example.com/primary.jpg"


def test_parse_ignores_malformed_and_price_less_nodes():
    body = "not json\n" + _ndjson(
        {"data": {"node": {"listing": {"id": "1", "marketplace_listing_title": "x"}}}},
        {"data": {"node": {"listing": _listing_node(2, "2-izbový byt", 700.0, "Bratislava")}}},
    )
    assert [i.listing_id for i in parse_marketplace_body(body)] == ["2"]


def test_parse_reads_reverse_geocode_detailed_and_state():
    # Shape captured from the live detail page of item 4304683253089888.
    body = _ndjson({"data": {"node": _listing_node(
        4304683253089888, "3 spální 1 kúpeľňa Byt/obytný dom", 220.0,
        "Trnava", state="TA", detailed=True)}})
    (item,) = parse_marketplace_body(body)
    assert item.city == "Trnava"
    assert item.state == "TA"
    assert item.price == 220.0


def test_to_listing_keeps_bratislava_rental():
    item = RawMarketplaceItem(
        listing_id="935682576143120",
        title="3-izbový byt, balkón, prenájom, Ružová dolina, Bratislava - Ružinov",
        price=810.0,
        city="Bratislava",
        image_url="https://scontent.example.com/x.jpg",
        posted_at="2026-12-29T15:31:16+00:00",
    )
    listing = marketplace_item_to_listing(item)
    assert listing is not None
    assert listing.id == "935682576143120"
    assert listing.source == "facebook_marketplace"
    assert listing.url == "https://www.facebook.com/marketplace/item/935682576143120/"
    assert listing.price == 810.0
    assert listing.district == "Ružinov"
    assert listing.layout_class == "primary"
    assert listing.image_url == "https://scontent.example.com/x.jpg"
    assert listing.verified is None


def test_to_listing_drops_foreign_state_even_with_clean_title():
    # The captured Trnava listing: clean title, no town named, state TA.
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="4304683253089888",
        title="3 spální 1 kúpeľňa Byt/obytný dom", price=220.0,
        city="Trnava", state="TA",
    )) is None


def test_to_listing_state_gate_beats_title_rescue():
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="1", title="2-izbový byt, Bratislava – Petržalka",
        price=700.0, city="Košice", state="KI",
    )) is None
    # BL (Bratislava region) is not enough: a suburb city drops even
    # with a clean title. A Bratislava/district city in BL stays.
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="2", title="2-izbový byt na prenájom",
        price=700.0, city="Senec", state="BL",
    )) is None
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="3", title="2-izbový byt na prenájom",
        price=700.0, city="Bratislava", state="BL",
    )) is not None
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="4", title="2-izbový byt na prenájom",
        price=700.0, city="Jarovce", state="BL",
    )) is not None


def test_to_listing_drops_single_room_titles():
    base = dict(city="Bratislava", price=400.0)
    assert marketplace_item_to_listing(
        RawMarketplaceItem(
            listing_id="1", title="Prenájom nepriechodnej izby, Bratislava", **base
        )
    ) is None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(
            listing_id="2", title="Izba nepriechodna na prenajom, Petržalka", **base
        )
    ) is None
    # A whole flat mentioning a nepriechodná izba is kept.
    assert marketplace_item_to_listing(
        RawMarketplaceItem(
            listing_id="3",
            title="2+1 byt, nepriechodná izba 15 m2, Ružinov, Bratislava",
            **base,
        )
    ) is not None


def test_parse_backfills_location_from_later_capture():
    # The Piešťany item (1173267015084705): a location-less first node
    # must not shadow a later capture carrying city/state.
    body = _ndjson(
        {"data": {"node": {
            "id": "1173267015084705",
            "marketplace_listing_title": "Na prenajom od 01.01.2027",
            "listing_price": {"amount": "500.00"},
        }}},
        {"data": {"node": _listing_node(
            1173267015084705, "Na prenajom od 01.01.2027", 500.0,
            "Piešťany", state="TA")}},
    )
    (item,) = parse_marketplace_body(body)
    assert item.city == "Piešťany"
    assert item.state == "TA"
    assert marketplace_item_to_listing(item) is None


def test_merge_marketplace_items_backfills_location():
    first = RawMarketplaceItem(
        listing_id="1", title="2-izbový byt na prenájom", price=700.0,
    )
    located = RawMarketplaceItem(
        listing_id="1", title="2-izbový byt na prenájom", price=700.0,
        city="Senec", state="BL",
    )
    (merged,) = merge_marketplace_items([first], [located])
    assert merged.city == "Senec"
    assert merged.state == "BL"


def test_to_listing_drops_foreign_city_without_state():
    # A known foreign city drops even when the feed node carried no
    # region code — checking the city only alongside a state let
    # Piešťany through with a location-less title.
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="1173267015084705", title="Na prenajom od 01.01.2027",
        price=500.0, city="Piešťany",
    )) is None
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="2", title="2-izbový byt na prenájom", price=700.0,
        city="Senec",
    )) is None
    assert is_foreign_location_item(RawMarketplaceItem(
        listing_id="3", title="2-izbový byt", price=700.0, city="Piešťany",
    ))
    # ...but a Bratislava/district city without a state stays.
    assert marketplace_item_to_listing(RawMarketplaceItem(
        listing_id="4", title="2-izbový byt na prenájom", price=700.0,
        city="Jarovce",
    )) is not None


def test_locations_from_html_and_apply_location():
    # Detail-page shape: reverse_geocode_detailed on the listing node.
    payload = {"data": {"node": {
        "__typename": "GroupCommerceProductItem",
        "id": "1173267015084705",
        "location": {"reverse_geocode_detailed": {
            "city": "Piešťany", "state": "TA", "postal_code": "921 01",
        }},
    }}}
    html = (
        '<html><head><script type="application/json">'
        + json.dumps(payload, ensure_ascii=False)
        + "</script></head></html>"
    )
    assert locations_from_html(html) == {
        "1173267015084705": ("Piešťany", "TA")
    }
    item = RawMarketplaceItem(
        listing_id="1173267015084705", title="Na prenajom od 01.01.2027",
        price=500.0,
    )
    apply_location(item, locations_from_html(html))
    assert (item.city, item.state) == ("Piešťany", "TA")
    assert marketplace_item_to_listing(item) is None


def test_to_listing_filters_non_bratislava_over_budget_and_sales():
    base = dict(city="Bratislava", price=700.0)
    # No location at all: fall back to the title blacklist. (A known
    # Bratislava city wins over a foreign town mentioned in the title.)
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="1", title="2-izbový byt na prenájom, Žilina",
                           price=700.0)
    ) is None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="7", title="2-izbový byt v rodinnom dome – Kittsee",
                           price=700.0)
    ) is None
    # ...unless the title also shows Bratislava evidence.
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="8", title="2-izbový byt, Bratislava – Petržalka", **base)
    ) is not None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="2", title="2-izbový byt na prenájom", **{**base, "price": 214900.0})
    ) is None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="3", title="Na predaj 2-izbový byt, Bratislava", **base)
    ) is None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="4", title="Prenajom izbu, Bratislava", **base)
    ) is None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="5", title="Hľadám byt v Bratislave", **base)
    ) is None
    assert marketplace_item_to_listing(
        RawMarketplaceItem(listing_id="6", title="2-izbový byt", **{**base, "price": None})
    ) is None
