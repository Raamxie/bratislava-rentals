"""Cross-source deduplication.

The same flat is frequently posted on both nehnutelnosti.sk and
bazos.sk (often by the same agency), and the same Facebook post is
cross-posted to several groups. Dedupe keeps the first copy in input
order — pipeline feeds nehnutelnosti first because its data is
richer — and drops later matches.

A match needs all of: same price (±€1), similar title (normalised,
diacritics stripped, SequenceMatcher ratio >= 0.90 — or one title being
a long prefix of the other, since bazos card titles are truncated
mid-word), and area close (when both are known). Conservative on
purpose: two genuinely different flats with similar titles must not
collapse into one.

Stronger signals bypass the title/area gates:

* the same bare id on nehnutelnosti.sk and reality.sk — both sites
  are front-ends for the same UnitedClassifieds catalogue, so an id
  match is the same ad even if a parser drifts on price or area;
* a shared photo identity (the stable file segment of an image URL,
  ignoring the signed query string) at the same price — the same
  photo re-posted under a new id / in another group. Placeholder
  images (``empty.gif``) never count.

In ``strict`` mode (Facebook) a title+price match alone is not enough:
Marketplace titles are templated (``1 spálňa 1 kúpeľňa Byt/obytný
dom``) and shared by unrelated flats, so a corroborating signal is
required — a shared photo, both areas known and close, both districts
known and equal, or long descriptions that match.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from .models import Listing

_TITLE_THRESHOLD = 0.90
_AREA_TOLERANCE = 2.0
# Verbatim titles at the same price and all-in price: areas can differ
# by a balcony/loggia counted on one site only (55 m² vs 50 m² for the
# same flat), so allow a wider gap for that case alone.
_AREA_RELAXED_TOLERANCE = 10.0
_PRICE_TOLERANCE = 1.0
_DESCRIPTION_MIN_LEN = 50
_DESCRIPTION_THRESHOLD = 0.95
# A truncated title (e.g. a bazos card cut off mid-word) counts as a
# match only when the shorter title is a substantial prefix of the
# longer one — short generic titles must not collapse on prefix alone.
_MIN_PREFIX_LEN = 20
_MIN_PREFIX_WORDS = 4

# nehnutelnosti.sk and reality.sk share one catalogue: the same ad
# carries the same ``Ju…`` id on both, with the same photo.
_UNITED_CLASSIFIEDS_SOURCES = {"nehnutelnosti", "reality"}

_PLACEHOLDER_STEMS = {
    "empty", "placeholder", "no-image", "noimage", "no_photo",
    "blank", "default", "missing", "not-found",
}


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


def _is_facebook(source: str) -> bool:
    return source.startswith("facebook")


def _prices_close(a: Listing, b: Listing) -> bool:
    return (
        a.price is not None
        and b.price is not None
        and abs(a.price - b.price) <= _PRICE_TOLERANCE
    )


def _same_unitedclassifieds_id(a: Listing, b: Listing) -> bool:
    """Same ad on nehnutelnosti.sk and reality.sk (shared catalogue)."""

    return (
        bool(a.id)
        and a.id == b.id
        and a.source != b.source
        and {a.source, b.source} <= _UNITED_CLASSIFIEDS_SOURCES
    )


def _photo_identity(url: str | None) -> str | None:
    """Stable identity of an image, ignoring host/query signing.

    Facebook CDN URLs rotate the ``oh``/``oe`` signature but keep the
    ``<id>_<id>_<id>_n`` file segment; UnitedClassifieds keeps the
    ``<token>_fss`` segment across its nehnutelnosti/reality wrappers.
    Short or placeholder file names (``empty.gif``, ``1.jpg``) carry no
    identity and return ``None``.
    """

    if not url:
        return None
    segment = unquote(urlsplit(url).path).rsplit("/", 1)[-1].lower()
    stem = segment.rsplit(".", 1)[0] if "." in segment else segment
    if len(stem) < 8 or stem in _PLACEHOLDER_STEMS or stem.startswith("empty"):
        return None
    return stem


def _share_photo(a: Listing, b: Listing) -> bool:
    a_ids = {_photo_identity(url) for url in a.all_image_urls()}
    b_ids = {_photo_identity(url) for url in b.all_image_urls()}
    return bool((a_ids - {None}) & (b_ids - {None}))


def _descriptions_match(a: Listing, b: Listing) -> bool:
    desc_a, desc_b = (a.description or "").strip(), (b.description or "").strip()
    if len(desc_a) < _DESCRIPTION_MIN_LEN or len(desc_b) < _DESCRIPTION_MIN_LEN:
        return False
    norm_a, norm_b = normalize_title(desc_a), normalize_title(desc_b)
    return bool(norm_a and norm_b and difflib.SequenceMatcher(None, norm_a, norm_b).ratio() >= _DESCRIPTION_THRESHOLD)


def _strictly_corrobated(a: Listing, b: Listing) -> bool:
    """Extra evidence required in strict mode (see module docstring)."""

    if _share_photo(a, b):
        return True
    if (
        a.area is not None
        and b.area is not None
        and abs(a.area - b.area) <= _AREA_TOLERANCE
    ):
        return True
    if a.district and b.district and a.district == b.district:
        return True
    return _descriptions_match(a, b)


def _is_duplicate(a: Listing, b: Listing, *, strict: bool = False) -> bool:
    if a.key == b.key:
        return True
    if _same_unitedclassifieds_id(a, b):
        return True
    if _prices_close(a, b) and _share_photo(a, b):
        return True
    if not _prices_close(a, b):
        return False
    if a.area is not None and b.area is not None and abs(a.area - b.area) > _AREA_TOLERANCE:
        identical_title = normalize_title(a.title) == normalize_title(b.title)
        same_total = (
            a.total_price is not None
            and b.total_price is not None
            and a.total_price == b.total_price
        )
        if not (
            identical_title
            and same_total
            and abs(a.area - b.area) <= _AREA_RELAXED_TOLERANCE
        ):
            return False
    if not _titles_match(a, b):
        return False
    # Facebook-vs-Facebook is always strict, even for callers that did
    # not opt in: templated Marketplace titles are shared by unrelated
    # flats, and a title+price match alone must not collapse them.
    # (Shared-photo / UnitedClassifieds matches above already returned.)
    if (strict or (_is_facebook(a.source) and _is_facebook(b.source))) and not _strictly_corrobated(a, b):
        return False
    return True


def dedupe_listings(listings: list[Listing], *, strict: bool = False) -> list[Listing]:
    """Drop later duplicates, keeping the first occurrence of each flat."""

    kept: list[Listing] = []
    for listing in listings:
        if any(_is_duplicate(listing, other, strict=strict) for other in kept):
            continue
        kept.append(listing)
    return kept


def drop_duplicates_against(
    fresh: list[Listing], existing: list[Listing], *, strict: bool = False
) -> list[Listing]:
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
            other.key != listing.key
            and _is_duplicate(listing, other, strict=strict)
            for other in existing
        )
    ]


def prune_stored_duplicates(
    listings: list[Listing], *, strict: bool = False
) -> tuple[list[Listing], list[str]]:
    """Drop duplicates already in the store, keeping the earliest copy.

    Dedupe only guarded *incoming* listings, so duplicates stored
    before the cross-run guard existed — or slipped through a gate —
    stayed in ``data/listings.json`` forever. Callers pass the dropped
    keys as ``prune_keys`` to ``merge_listings`` so they are removed
    from the payload. Returns (kept, dropped_keys), kept in earliest-
    ``first_seen`` order (input order breaks ties).
    """

    ordered = [
        item
        for _, item in sorted(
            enumerate(listings), key=lambda pair: (pair[1].first_seen or "", pair[0])
        )
    ]
    kept = dedupe_listings(ordered, strict=strict)
    kept_keys = {item.key for item in kept}
    return kept, [item.key for item in listings if item.key not in kept_keys]
