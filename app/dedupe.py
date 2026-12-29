"""Cross-source deduplication.

The same flat is frequently posted on both nehnutelnosti.sk and
bazos.sk (often by the same agency). Dedupe keeps the first copy in
input order — pipeline feeds nehnutelnosti first because its data is
richer — and drops later matches.

A match needs all of: same price (±€1), similar title (normalised,
diacritics stripped, SequenceMatcher ratio >= 0.90), and area close
(when both are known). Conservative on purpose: two genuinely
different flats with similar titles must not collapse into one.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from .models import Listing

_TITLE_THRESHOLD = 0.90
_AREA_TOLERANCE = 2.0
_PRICE_TOLERANCE = 1.0


def normalize_title(title: str) -> str:
    """Lowercase, strip diacritics and punctuation, collapse spaces."""

    decomposed = unicodedata.normalize("NFKD", title or "")
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", " ", ascii_text.lower())
    return cleaned.strip()


def _is_duplicate(a: Listing, b: Listing) -> bool:
    if a.key == b.key:
        return True
    if a.price is None or b.price is None or abs(a.price - b.price) > _PRICE_TOLERANCE:
        return False
    if a.area is not None and b.area is not None and abs(a.area - b.area) > _AREA_TOLERANCE:
        return False
    if not a.title or not b.title:
        return False
    ratio = difflib.SequenceMatcher(
        None, normalize_title(a.title), normalize_title(b.title)
    ).ratio()
    return ratio >= _TITLE_THRESHOLD


def dedupe_listings(listings: list[Listing]) -> list[Listing]:
    """Drop later duplicates, keeping the first occurrence of each flat."""

    kept: list[Listing] = []
    for listing in listings:
        if any(_is_duplicate(listing, other) for other in kept):
            continue
        kept.append(listing)
    return kept
