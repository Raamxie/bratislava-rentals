from app.facebook import parse_pasted_post

GROUP_POST = """Prenájom 2+1 bytu, Bratislava-Ružinov
Kompletne zariadený 2+1 byt, 65 m2, 4. poschodie s výťahom, balkón.
Nájom: 850 € mesačne vrátane energií.
Voľný od 1. 2. 2027. Kontakt: 0900 000 000"""

MARKETPLACE_POST = """Zariadený 2-izbový byt na prenájom, Petržalka
Cena: 700 € / mesiac + služby 150 €
Balkón, výťah, parkovanie. Voľný ihneď."""


def test_group_post_parses():
    item = parse_pasted_post(GROUP_POST, url="https://www.facebook.com/groups/123/posts/456")
    assert item is not None
    assert item.source == "facebook_group"
    assert item.price == 850
    assert item.total_price == 850
    assert item.layout_class == "primary"
    assert item.layout_raw == "2+1"
    assert item.district == "Ružinov"
    assert item.furnished is True
    assert item.area == 65
    assert item.available_from == "2027-02-01"
    assert item.balcony and item.elevator


def test_marketplace_post_parses():
    item = parse_pasted_post(MARKETPLACE_POST, kind="facebook_marketplace")
    assert item is not None
    assert item.source == "facebook_marketplace"
    assert item.price == 700
    assert item.total_price == 850
    assert item.district == "Petržalka"
    assert item.available_immediately is True


def test_same_text_same_id():
    assert parse_pasted_post(GROUP_POST).id == parse_pasted_post(GROUP_POST).id


def test_no_price_returns_none():
    assert parse_pasted_post("Krásny byt, ozvite sa!", kind="facebook_group") is None


def test_single_room_and_garsonka_posts_rejected():
    assert parse_pasted_post(
        "Prenájom nepriechodnej izby s balkónom, Bratislava\nCena: 350 € mesačne",
        kind="facebook_group",
    ) is None
    assert parse_pasted_post(
        "Prenájom iba izby v 3-izbovom byte\nNájomné 400 € na osobu mesačne",
        kind="facebook_group",
    ) is None
    assert parse_pasted_post(
        "Prenájom dvojgarzónky, Ružinov\nCena: 600 € mesačne",
        kind="facebook_group",
    ) is None


def test_foreign_town_post_rejected_but_per_person_whole_flat_kept():
    assert parse_pasted_post(
        "PRIESTRANNÝ 3 izbový byt Senec Sokolská\nCena: 750 € mesačne",
        kind="facebook_group",
    ) is None
    # Whole flat quoted per person is not a single-room offer.
    item = parse_pasted_post(
        "2-izbový byt na prenájom – Bratislava, Petržalka\n"
        "Dve nepriechodné izby. Cena prenájmu: 350 € na osobu",
        kind="facebook_group",
    )
    assert item is not None
    assert item.layout_class == "fallback"


def test_unknown_kind_falls_back_to_group():
    assert parse_pasted_post(GROUP_POST, kind="something_else").source == "facebook_group"
