"""Offline tests for app.facebook_collector parsing (no browser)."""

import json

from app.facebook_collector import (
    _chronological_group_url,
    is_seeker_post,
    merge_posts,
    parse_embedded_json,
    parse_graphql_body,
    post_to_listing,
    select_candidates,
)

GROUP = "https://www.facebook.com/groups/724349171023932/"

OFFER = (
    "Ponúkam na prenájom 2+1 byt, Ružinov\n"
    "Kompletne zariadený 2+1 byt 65 m2 s balkónom a výťahom.\n"
    "Nájom: 850 € mesačne vrátane energií.\n"
    "Voľný od 1. 2. 2027. Kontakt: 0900 111 222"
)
TRANSLATION = (
    "Offer for rent 2+1 flat, Ružinov\n"
    "Fully furnished 2+1 flat 65 m2 with balcony and lift.\n"
    "Rent: 850 € monthly including utilities.\n"
    "Free from 1. 2. 2027. Contact: 0900 111 222"
)
SEEKER = (
    "Hľadám byt v Bratislave\n"
    "Do 700 € hľadám pre seba prenájom 2-izbového bytu v Petržalke od februára."
)


def _attachments(*uris):
    return [
        {"__typename": "GraphImage", "media": {"image": {"uri": uri, "width": 1080, "height": 1080}}}
        for uri in uris
    ]


def _story(post_id, text, *, creation_time=None, with_permalink=True, attachments=()):
    inner = {
        "id": "Uzpf_fake",
        "message": {"text": text},
        "is_text_only_story": True,
    }
    if with_permalink:
        inner["permalink_url"] = (
            f"https://www.facebook.com/groups/724349171023932/permalink/{post_id}/"
        )
    node = {
        "id": "ZmVlZGJhY2s6ZmFrZQ==",
        "post_id": str(post_id),
        "message": {"text": text},
        "comet_sections": {"message": {"story": inner}},
        "attachments": _attachments(*attachments),
    }
    if creation_time is not None:
        node["creation_time"] = creation_time
    return node


def _ndjson(*payloads):
    return "\n".join(json.dumps(p, ensure_ascii=False) for p in payloads)


def test_graphql_dedupes_and_keeps_timestamp():
    body = _ndjson(
        {"data": {"node": _story(29321847487514052, OFFER, creation_time=1798558276)}},
        # Same story again via its nested message node only.
        {"data": {"node": {"comet_sections": {"message": {"story": {
            "message": {"text": OFFER},
            "url": "https://www.facebook.com/groups/724349171023932/posts/29321847487514052/",
        }}}}}},
    )
    posts = parse_graphql_body(body, GROUP)
    assert len(posts) == 1
    assert posts[0].post_id == "29321847487514052"
    assert posts[0].url == (
        "https://www.facebook.com/groups/724349171023932/posts/29321847487514052/"
    )
    assert posts[0].posted_at == "2026-12-29T15:31:16+00:00"
    assert posts[0].text == OFFER


def test_graphql_extracts_attachment_photo_uris():
    body = _ndjson({"data": {"node": _story(
        42, OFFER, attachments=(
            "https://scontent.example.com/1.jpg",
            "https://scontent.example.com/2.jpg",
            "https://scontent.example.com/1.jpg",  # duplicate
        ))}})
    (post,) = parse_graphql_body(body, GROUP)
    assert post.image_urls == [
        "https://scontent.example.com/1.jpg",
        "https://scontent.example.com/2.jpg",
    ]


def test_graphql_extracts_nested_story_attachments_dict_shape():
    # Attachments may sit on the nested story as {"nodes": [...]} with
    # the photo under media.photo.image instead of media.image.
    story = {
        "message": {"text": OFFER},
        "url": "https://www.facebook.com/groups/724349171023932/posts/43/",
        "attachments": {"nodes": [
            {"__typename": "PhotoAttachment",
             "media": {"photo": {"image": {"uri": "https://scontent.example.com/a.jpg"}}}},
        ]},
    }
    body = _ndjson({"data": {"node": {
        "post_id": "43",
        "comet_sections": {"message": {"story": story}},
    }}})
    (post,) = parse_graphql_body(body, GROUP)
    assert post.image_urls == ["https://scontent.example.com/a.jpg"]


def test_post_to_listing_carries_photo_gallery():
    from app.facebook_collector import RawPost

    post = RawPost("77", GROUP, OFFER, group_url=GROUP,
                   image_urls=["https://scontent.example.com/1.jpg",
                               "https://scontent.example.com/2.jpg"])
    item = post_to_listing(post)
    assert item is not None
    assert item.image_url == "https://scontent.example.com/1.jpg"
    assert item.image_urls == ["https://scontent.example.com/1.jpg",
                              "https://scontent.example.com/2.jpg"]


def test_graphql_skips_translations_and_idless_nodes():
    node = _story(29321847487514052, OFFER)
    node["comet_sections"]["message_container"] = {
        "story": {"translation": {"message": {"text": TRANSLATION}}}
    }
    body = _ndjson({"data": {"node": node}})
    posts = parse_graphql_body(body, GROUP)
    assert len(posts) == 1
    assert posts[0].text == OFFER  # Slovak original, not the translation

    highlight = {"data": {"node": {"id": "Uzpf_highlight",
                                   "message": {"text": "Staňte sa členom tejto skupiny a využívajte jej výhody."}}}}
    assert parse_graphql_body(_ndjson(highlight), GROUP) == []


def test_graphql_timestamp_from_wrapper_without_message():
    # Real shape: post_id + creation_time sit on a feed-unit wrapper;
    # the message text is nested under comet_sections, no timestamp.
    wrapper = {
        "post_id": "29321847487514052",
        "creation_time": 1798558276,
        "comet_sections": {"message": {"story": {
            "message": {"text": OFFER},
            "url": "https://www.facebook.com/groups/724349171023932/posts/29321847487514052/",
        }}},
    }
    posts = parse_graphql_body(_ndjson({"data": {"node": wrapper}}), GROUP)
    assert len(posts) == 1
    assert posts[0].posted_at == "2026-12-29T15:31:16+00:00"


def test_graphql_ignores_malformed_lines():
    body = "not json\n" + _ndjson({"data": {"node": _story(42, OFFER)}}) + "\n"
    assert len(parse_graphql_body(body, GROUP)) == 1


def test_embedded_json_parses_first_batch():
    payload = {"require": [[None, None, None, [
        {"__bbox": {"result": {"data": {"node": _story(29322789374086530, OFFER)}}}}
    ]]]}
    html = (
        '<html><body><script type="application/json">'
        + json.dumps(payload, ensure_ascii=False)
        + "</script></body></html>"
    )
    posts = parse_embedded_json(html, GROUP)
    assert len(posts) == 1
    assert posts[0].post_id == "29322789374086530"


def test_merge_posts_keeps_longest():
    from app.facebook_collector import RawPost

    short = RawPost("1", "u", "short text here", group_url=GROUP)
    long_ = RawPost("1", "u", "a much longer version of the same post", group_url=GROUP)
    assert merge_posts([short], [long_])[0].text.startswith("a much longer")


def test_chronological_group_url():
    # Plain config URL gains the chronological sort.
    assert _chronological_group_url(GROUP) == (
        "https://www.facebook.com/groups/724349171023932/"
        "?sorting_setting=CHRONOLOGICAL"
    )
    # No trailing slash, and an existing activity sort is replaced.
    assert _chronological_group_url(
        "https://www.facebook.com/groups/abc?sorting_setting=RECENT_ACTIVITY"
    ) == "https://www.facebook.com/groups/abc?sorting_setting=CHRONOLOGICAL"
    # Other parameters and the fragment survive.
    assert _chronological_group_url(
        "https://www.facebook.com/groups/abc/?foo=1#frag"
    ) == (
        "https://www.facebook.com/groups/abc/?foo=1"
        "&sorting_setting=CHRONOLOGICAL#frag"
    )


def test_merge_posts_newest_first():
    from app.facebook_collector import RawPost

    older = RawPost("1", "u", "older deal", posted_at="2026-12-20T10:00:00+00:00",
                    group_url=GROUP)
    newer = RawPost("2", "u", "newer deal", posted_at="2026-12-29T15:31:16+00:00",
                    group_url=GROUP)
    undated = RawPost("3", "u", "undated deal", group_url=GROUP)
    assert [p.post_id for p in merge_posts([older, undated], [newer])] == [
        "2", "1", "3",
    ]


def test_seeker_detection():
    assert is_seeker_post(SEEKER)
    assert not is_seeker_post(OFFER)
    assert not is_seeker_post("Hľadáme spoľahlivých nájomníkov do nášho 2-izbového bytu. Nájom 700 €.")
    assert is_seeker_post("Looking for a 2 room apartment in Petržalka, budget 700 €.")


def test_post_to_listing_offer():
    from app.facebook_collector import RawPost

    post = RawPost("29321847487514052", GROUP + "posts/29321847487514052/",
                   OFFER, posted_at="2026-12-29T15:31:16+00:00", group_url=GROUP)
    item = post_to_listing(post)
    assert item is not None
    assert item.id == "29321847487514052"
    assert item.source == "facebook_group"
    assert item.price == 850
    assert item.total_price == 850
    assert item.layout_class == "primary"
    assert item.district == "Ružinov"
    assert item.furnished is True
    assert item.available_from == "2027-02-01"
    assert item.posted_at == "2026-12-29T15:31:16+00:00"
    assert item.verified is None  # unchecked, not a "dead link"
    assert "0900 111 222" not in item.description  # phone scrubbed


def test_post_to_listing_skips_seeker_and_priceless():
    from app.facebook_collector import RawPost

    assert post_to_listing(RawPost("9", GROUP, SEEKER, group_url=GROUP)) is None
    assert post_to_listing(RawPost("10", GROUP, "Krásny byt, ozvite sa!", group_url=GROUP)) is None


def test_post_to_listing_skips_single_room_offer():
    from app.facebook_collector import RawPost

    room = (
        "Ponúkam izbu v Ružinove, Rovníkova ul., blízko Avionu.\n"
        "Byt je zariadený, zrekonštruovaný, s internetom. "
        "Izba je voľná ihneď a prenajíma sa len 1 osobe za 280 €."
    )
    assert post_to_listing(RawPost("11", GROUP, room, group_url=GROUP)) is None


def test_post_to_listing_skips_room_in_shared_flat():
    # Mentions a room count, but the rental object is still one room.
    from app.facebook_collector import RawPost

    room = (
        "Ponúkame na prenájom izbu pre dievča v 3-izbovom byte na Mesačnej ulici v Ružinove, "
        "kde bývajú výhradne dievčatá, za 310 € mesačne vrátane energií."
    )
    assert post_to_listing(RawPost("12", GROUP, room, group_url=GROUP)) is None


def test_select_candidates_drops_cross_post_seen_in_later_run(tmp_path):
    # Same post in a second group gets a new per-group id, so same-batch
    # dedupe alone would store and notify it again. The stored copy
    # (corroborated by district + area) must win.
    from app.config import AppConfig
    from app.models import Listing
    from app.store import save_listings

    stored = Listing(
        id="111", source="facebook_group",
        title="🏡 Hľadáme spoľahlivých nájomníkov do nášho 2-izbového bytu v Karlovej Vsi",
        url="https://www.facebook.com/groups/1/posts/111/", price=640.0, area=54.0,
        district="Karlova Ves",
    )
    duplicate = Listing(
        id="222", source="facebook_group",
        title="🏡 Hľadáme spoľahlivých nájomníkov do nášho 2-izbového bytu v Karlovej Vsi",
        url="https://www.facebook.com/groups/2/posts/222/", price=640.0, area=54.0,
        district="Karlova Ves",
    )
    path = tmp_path / "listings.json"
    save_listings(path, {"updated_at": None, "listings": [stored.to_dict()]})
    candidates, _, _ = select_candidates([duplicate], AppConfig(), listings_path=path)
    assert candidates == []


def test_post_to_listing_skips_sale_and_scrubs_international_phone():
    from app.facebook_collector import RawPost

    sale = (
        "Resido Concept Vám prináša na predaj 3,5-izbový byt na Kostlivého ulici v Ružinove. "
        "Cena: 158,43 € za m². Tel.: +421 903 069 654"
    )
    assert post_to_listing(RawPost("13", GROUP, sale, group_url=GROUP)) is None

    offer = (
        "Ponúkam na prenájom 2+1 byt, Ružinov\n"
        "Kompletne zariadený 2+1 byt 65 m2 s balkónom. "
        "Nájom: 850 € mesačne. Kontakt: +421903069654"
    )
    item = post_to_listing(RawPost("14", GROUP, offer, group_url=GROUP))
    assert item is not None
    assert "+421903069654" not in item.description
    assert "[phone hidden]" in item.description
