"""Hard filters. Anything rejected here never reaches the dashboard."""

from __future__ import annotations

from .config import SearchConfig
from .extract import classify_layout, is_foreign_location, is_seeker_post
from .models import Listing


def passes_hard_filters(listing: Listing, config: SearchConfig) -> tuple[bool, str | None]:
    """Return (kept, reason_if_rejected)."""

    if is_seeker_post(f"{listing.title}\n{listing.description or ''}"):
        return False, "seeker post (looking for housing, not an offer)"
    if listing.price is None:
        return False, "no price"
    if listing.price > config.max_price:
        return False, f"rent €{listing.price:g} over cap €{config.max_price:g}"
    if is_foreign_location(listing.title, listing.description or "", city=listing.city):
        return False, "not Bratislava (foreign city/town)"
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


def refilter_stored_listings(
    existing: dict,
    config: SearchConfig,
    weights: dict[str, int] | None = None,
    protected_keys: set[str] | frozenset[str] | None = None,
) -> tuple[dict, set[str]]:
    """Re-check stored listings against the current layout/city rules.

    Stored entries are otherwise never revisited: ``merge_listings``
    keeps every key not re-fetched this run, so tightening the parsers
    alone would leave garsonkas, single rooms and foreign towns in
    place indefinitely. Each parseable stored listing is re-classified
    from its title/description and re-run through the hard filters;
    survivors are re-scored (scores go stale when the layout class
    changes). Listings whose key or bare id is in ``protected_keys``
    (saved favourites) are kept untouched. ``layout=unknown`` alone
    still keeps, exactly as for fresh listings.

    Returns (cleaned_existing_payload, pruned_keys) for use with
    ``merge_listings(..., prune_keys=pruned_keys)``.
    """

    from .scoring import score_listing

    protected = set(protected_keys or set())
    cleaned: list[dict] = []
    pruned: set[str] = set()
    for raw in existing.get("listings", []):
        if not isinstance(raw, dict):
            cleaned.append(raw)
            continue
        try:
            listing = Listing.from_dict(raw)
        except (KeyError, TypeError, ValueError):
            cleaned.append(raw)  # unparseable: do not drop data we cannot read
            continue
        if listing.key in protected or listing.id in protected:
            cleaned.append(raw)
            continue
        listing.layout_class, listing.layout_raw = classify_layout(
            listing.title, listing.description or "", listing.rooms, listing.category
        )
        if not passes_hard_filters(listing, config)[0]:
            pruned.add(listing.key)
            continue
        score_listing(listing, config, weights)
        scored = listing.to_dict()
        for field in ("first_seen", "last_seen", "is_new"):
            if field in raw:
                scored[field] = raw[field]
        cleaned.append(scored)
    return {"updated_at": existing.get("updated_at"), "listings": cleaned}, pruned
