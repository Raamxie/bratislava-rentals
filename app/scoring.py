"""Rule-based scoring. Transparent: every point comes with a reason."""

from __future__ import annotations

from .config import SearchConfig
from .models import Listing

_DEFAULT_WEIGHTS = {
    "price_max": 15,
    "total_max": 20,
    "layout_primary": 25,
    "layout_fallback": 12,
    "furnished": 15,
    "available": 10,
    "area_max": 8,
    "amenity_max": 6,
}


def score_listing(listing: Listing, config: SearchConfig, weights: dict[str, int] | None = None) -> Listing:
    w = {**_DEFAULT_WEIGHTS, **(weights or {})}
    score = 0
    reasons: list[str] = []

    if listing.price is not None:
        if listing.price <= 800:
            score += w["price_max"]
            reasons.append(f"€{listing.price:g}/mo rent")
        elif listing.price <= 900:
            score += max(1, w["price_max"] * 2 // 3)
            reasons.append(f"€{listing.price:g}/mo rent")
        else:
            score += max(1, w["price_max"] // 2)
            reasons.append(f"€{listing.price:g}/mo rent")

    if listing.total_price is not None:
        if listing.total_price <= config.max_total_price:
            score += w["total_max"]
            reasons.append(f"€{listing.total_price:g} all-in")
        elif listing.total_price <= config.max_total_price + 150:
            score += w["total_max"] // 2
            reasons.append(f"€{listing.total_price:g} all-in (over €{config.max_total_price:g})")
        else:
            reasons.append(f"€{listing.total_price:g} all-in (over budget)")
    else:
        reasons.append("utilities not stated")

    if listing.layout_class == "primary":
        score += w["layout_primary"]
        reasons.append(f"layout {listing.layout_raw or '3+ rooms'}")
    elif listing.layout_class == "fallback":
        score += w["layout_fallback"]
        reasons.append(f"fallback layout {listing.layout_raw or '2+kk'}")
    else:
        reasons.append("layout unclear — check rooms")

    if listing.furnished is True:
        score += w["furnished"]
        reasons.append("furnished")
    elif listing.furnished is False:
        reasons.append("unfurnished")
    else:
        reasons.append("furnished unknown")

    if listing.available_immediately:
        score += w["available"]
        reasons.append("available now")
    elif listing.available_from:
        if listing.available_from <= "2027-02-15":
            score += w["available"]
        else:
            score += w["available"] // 2
        reasons.append(f"from {listing.available_from}")
    else:
        reasons.append("availability date unknown")

    if listing.area is not None:
        if listing.area >= 70:
            score += w["area_max"]
            reasons.append(f"{listing.area:g} m²")
        elif listing.area >= 55:
            score += w["area_max"] * 2 // 3
            reasons.append(f"{listing.area:g} m²")
        elif listing.area >= 45:
            score += w["area_max"] // 3
            reasons.append(f"{listing.area:g} m²")

    # Parking deliberately excluded: the tenants do not have a car.
    amenities = sum([listing.balcony, listing.elevator])
    if amenities:
        score += min(w["amenity_max"], amenities * 2)

    listing.score = score
    listing.reasons = reasons
    return listing


def score_all(listings: list[Listing], config: SearchConfig, weights: dict[str, int] | None = None) -> list[Listing]:
    scored = [score_listing(item, config, weights) for item in listings]
    return sorted(scored, key=lambda item: (-item.score, item.price or float("inf")))
