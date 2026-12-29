from app.config import SearchConfig
from app.filters import passes_hard_filters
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
