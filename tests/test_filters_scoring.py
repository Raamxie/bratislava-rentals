from app.config import SearchConfig
from app.filters import passes_hard_filters, refilter_stored_listings
from app.models import Listing
from app.scoring import score_listing


def make_listing(**overrides) -> Listing:
    base = {
        "id": "abc123",
        "source": "nehnutelnosti",
        "title": "2+1 byt v Ružinove",
        "url": "https://www.nehnutelnosti.sk/detail/abc123/test",
        "price": 900.0,
        "total_price": 950.0,
        "area": 65.0,
        "rooms": 3,
        "layout_raw": "2+1",
        "layout_class": "primary",
        "district": "Ružinov",
        "furnished": True,
        "available_from": "2027-02-01",
    }
    base.update(overrides)
    return Listing(**base)


def test_good_listing_passes():
    kept, reason = passes_hard_filters(make_listing(), SearchConfig())
    assert kept and reason is None


def test_price_over_cap_rejected():
    kept, reason = passes_hard_filters(make_listing(price=1001), SearchConfig())
    assert not kept and "over cap" in reason


def test_excluded_layout_rejected():
    kept, _ = passes_hard_filters(make_listing(layout_class="excluded", layout_raw="1+1"), SearchConfig())
    assert not kept


def test_availability_after_flexible_window_rejected():
    kept, _ = passes_hard_filters(make_listing(available_from="2027-04-01"), SearchConfig())
    assert not kept


def test_seeker_posts_rejected():
    kept, reason = passes_hard_filters(
        make_listing(title="Hľadáme 1- až 2-izbový byt v Bratislave pre pár"), SearchConfig()
    )
    assert not kept and "seeker" in reason
    kept, _ = passes_hard_filters(
        make_listing(title="Hladame byt v rodinnom dome"), SearchConfig()
    )
    assert not kept
    # A landlord looking for tenants is an offer, not a seeker post.
    kept, _ = passes_hard_filters(
        make_listing(title="Prenájom 2+1 bytu — hľadáme spoľahlivých nájomníkov"), SearchConfig()
    )
    assert kept


def test_unfurnished_kept_when_only_preferred():
    kept, _ = passes_hard_filters(make_listing(furnished=False), SearchConfig(furnished="preferred"))
    assert kept


def test_unfurnished_rejected_when_hard():
    kept, _ = passes_hard_filters(make_listing(furnished=False), SearchConfig(furnished="hard"))
    assert not kept


def test_foreign_structured_city_rejected():
    kept, reason = passes_hard_filters(
        make_listing(city="Senec"), SearchConfig()
    )
    assert not kept and "not Bratislava" in reason
    # A Bratislava district as the structured city is Bratislava.
    kept, _ = passes_hard_filters(make_listing(city="Jarovce"), SearchConfig())
    assert kept


def test_foreign_town_in_text_rejected_unless_bratislava_evidence():
    kept, _ = passes_hard_filters(
        make_listing(title="PRIESTRANNÝ 3 izbový byt Senec Sokolská"), SearchConfig()
    )
    assert not kept
    # "smer Rovinka" with Bratislava district evidence is kept.
    kept, _ = passes_hard_filters(
        make_listing(
            title="PRENÁJOM 2-IZBOVÉHO BYTU V NOVOSTAVBE SMER ROVINKA",
            description="byt na Perličkovej ulici v Bratislave – Podunajských Biskupiciach",
        ),
        SearchConfig(),
    )
    assert kept


def test_refilter_stored_prunes_garsonka_single_room_and_foreign():
    existing = {
        "updated_at": "2026-12-30T00:00:00+00:00",
        "listings": [
            make_listing(id="good").to_dict(),
            make_listing(id="garz", title="Prenájom dvojgarzónky").to_dict(),
            make_listing(
                id="room", title="Prenájom nepriechodnej izby s balkónom"
            ).to_dict(),
            make_listing(id="senec", title="3-izbový byt Senec Sokolská").to_dict(),
            # Whole flat quoted per person: not a room offer, kept.
            make_listing(
                id="per-person",
                title="2-izbový byt na prenájom – Bratislava, Petržalka",
                description="Dve nepriechodné izby. Cena: 350 € na osobu",
                rooms=2,
                layout_class="unknown",
                layout_raw=None,
            ).to_dict(),
        ],
    }
    cleaned, pruned = refilter_stored_listings(existing, SearchConfig())
    kept_ids = {row["id"] for row in cleaned["listings"]}
    assert kept_ids == {"good", "per-person"}
    assert pruned == {"nehnutelnosti:garz", "nehnutelnosti:room", "nehnutelnosti:senec"}
    # Survivors are re-classified and re-scored.
    per_person = next(r for r in cleaned["listings"] if r["id"] == "per-person")
    assert per_person["layout_class"] == "fallback"
    assert per_person["score"] > 0


def test_refilter_protects_saved_favourites():
    existing = {
        "updated_at": None,
        "listings": [make_listing(id="garz", title="Prenájom dvojgarzónky").to_dict()],
    }
    cleaned, pruned = refilter_stored_listings(
        existing, SearchConfig(), protected_keys={"nehnutelnosti:garz"}
    )
    assert len(cleaned["listings"]) == 1 and pruned == set()
    # Bare-id protection works too.
    cleaned, pruned = refilter_stored_listings(
        existing, SearchConfig(), protected_keys={"garz"}
    )
    assert len(cleaned["listings"]) == 1 and pruned == set()


def test_primary_scores_above_fallback():
    primary = score_listing(make_listing(), SearchConfig())
    fallback = score_listing(
        make_listing(layout_class="fallback", layout_raw="2+kk", rooms=2), SearchConfig()
    )
    assert primary.score > fallback.score
    assert any("layout" in r.lower() or "2+1" in r for r in primary.reasons)
    assert any("furnished" in r for r in primary.reasons)
    assert any("all-in" in r for r in primary.reasons)


def test_parking_scores_nothing():
    # No car: parking must not add amenity points.
    base = score_listing(make_listing(), SearchConfig())
    with_parking = score_listing(make_listing(parking=True), SearchConfig())
    assert with_parking.score == base.score


def test_balcony_and_elevator_score_but_parking_adds_nothing_more():
    without_parking = score_listing(make_listing(balcony=True, elevator=True), SearchConfig())
    with_parking = score_listing(
        make_listing(balcony=True, elevator=True, parking=True), SearchConfig()
    )
    assert with_parking.score == without_parking.score
    assert without_parking.score == score_listing(make_listing(), SearchConfig()).score + 4
