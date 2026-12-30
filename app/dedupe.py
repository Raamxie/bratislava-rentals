"""Cross-source deduplication.

The same flat is frequently posted on both nehnutelnosti.sk and
bazos.sk (often by the same agency). Dedupe keeps the first copy in
input order — pipeline feeds nehnutelnosti first because its data is
richer — and drops later matches.

A match needs all of: same price (±€1), similar title (normalised,
diacritics stripped, SequenceMatcher ratio >= 0.90 — or one title being
a long prefix of the other, since bazos card titles are truncated
mid-word), and area close (when both are known). Conservative on
purpose: two genuinely different flats with similar titles must not
collapse into one.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from .models import Listing

_TITLE_THRESHOLD = 0.90
_AREA_TOLERANCE = 2.0
_PRICE_TOLERANCE = 1.0
# A truncated title (e.g. a bazos card cut off mid-word) counts as a
# match only when the shorter title is a substantial prefix of the
# longer one — short generic titles must not collapse on prefix alone.
_MIN_PREFIX_LEN = 20
_MIN_PREFIX_WORDS = 4


def normalize_title(title: str) -> str:
    """Lowercase, strip diacritics and punctuation, collapse spaces."""

    decomposed = unicodedata.normalize("NFKD", title or "")
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", " ", ascii_text.lower())
    return cleaned.strip()


def _titles_match(a: Listing, b: Listing) -> bool:
    norm_a, norm_b = normalize_title(a.title), normalize_title(b.title)
    if not norm_a or not norm_b:
        return False
    if difflib.SequenceMatcher(None, norm_a, norm_b).ratio() >= _TITLE_THRESHOLD:
        return True
    short, long = (norm_a, norm_b) if len(norm_a) <= len(norm_b) else (norm_b, norm_a)
    return (
        len(short) >= _MIN_PREFIX_LEN
        and len(short.split()) >= _MIN_PREFIX_WORDS
        and long.startswith(short)
    )


def _is_duplicate(a: Listing, b: Listing) -> bool:
    if a.key == b.key:
        return True
    if a.price is None or b.price is None or abs(a.price - b.price) > _PRICE_TOLERANCE:
        return False
    if a.area is not None and b.area is not None and abs(a.area - b.area) > _AREA_TOLERANCE:
        return False
    return _titles_match(a, b)


def dedupe_listings(listings: list[Listing]) -> list[Listing]:
    """Drop later duplicates, keeping the first occurrence of each flat."""

    kept: list[Listing] = []
    for listing in listings:
        if any(_is_duplicate(listing, other) for other in kept):
            continue
        kept.append(listing)
    return kept


def drop_duplicates_against(fresh: list[Listing], existing: list[Listing]) -> list[Listing]:
    """Drop fresh listings that duplicate an already-stored listing.

    Same-batch dedupe cannot catch a cross-post that arrives in a later
    run (e.g. the nehnutelnosti copy is stored first, then the bazos
    copy appears). The stored copy wins: the fresh duplicate is dropped
    so it is neither stored nor notified as new. Listings with the same
    ``source:id`` key as a stored one are refreshes, not duplicates.
    """

    if not existing:
        return list(fresh)
    return [
        listing
        for listing in fresh
        if not any(
            other.key != listing.key and _is_duplicate(listing, other)
            for other in existing
        )
    ]
