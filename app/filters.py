"""Hard filters. Anything rejected here never reaches the dashboard."""

from __future__ import annotations

from .config import SearchConfig
from .extract import is_seeker_post
from .models import Listing


def passes_hard_filters(listing: Listing, config: SearchConfig) -> tuple[bool, str | None]:
    """Return (kept, reason_if_rejected)."""

    if is_seeker_post(f"{listing.title}\n{listing.description or ''}"):
        return False, "seeker post (looking for housing, not an offer)"
    if listing.price is None:
        return False, "no price"
    if listing.price > config.max_price:
        return False, f"rent €{listing.price:g} over cap €{config.max_price:g}"
    if listing.layout_class == "excluded":
        return False, f"layout excluded ({listing.layout_raw or listing.category or '1 room'})"
    if (
        listing.available_from
        and config.max_available_from
        and listing.available_from > config.max_available_from
    ):
        return False, f"available only from {listing.available_from}"
    if config.min_area is not None and listing.area is not None and listing.area < config.min_area:
        return False, f"area {listing.area:g} m² below minimum {config.min_area:g} m²"
    if config.districts and listing.district and listing.district not in config.districts:
        return False, f"district {listing.district} not wanted"
    if config.furnished == "hard" and listing.furnished is not True:
        return False, "not confirmed furnished"
    return True, None


def filter_listings(listings: list[Listing], config: SearchConfig) -> list[Listing]:
    return [item for item in listings if passes_hard_filters(item, config)[0]]
