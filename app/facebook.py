"""Facebook group / Marketplace support — manual paste-import.

Groups and Marketplace are collected automatically by the local,
logged-in collector (app/facebook_collector.py and
app/marketplace.py, ``py scripts/fb_collect.py --marketplace``).
Manual paste-import remains as a fallback for anything the collector
misses: open Facebook in your own browser, copy the post text (and
the post or Marketplace URL if you can), and paste it into the
dashboard form. The same Slovak-text heuristics as the other sources
then extract price, layout, district, furnished status, area and
availability, and the import goes through the same filters and
scoring. Re-pasting the same text is a no-op: the id is a hash of
the normalised text.

source values: "facebook_group" / "facebook_marketplace".
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from . import extract
from .models import Listing

KINDS = ("facebook_group", "facebook_marketplace")


def _first_line_title(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:140]
    return "Facebook listing"


def parse_pasted_post(
    text: str,
    url: str = "",
    kind: str = "facebook_group",
    max_price: float = 1000.0,
) -> Listing | None:
    """Parse pasted Facebook text into a Listing, or None if unusable."""

    if kind not in KINDS:
        kind = "facebook_group"
    text = (text or "").strip()
    if len(text) < 10:
        return None
    price = extract.detect_price_from_text(text, max_price=max_price)
    if price is None:
        return None  # no plausible rent -> not something we can rank
    title = _first_line_title(text)
    # Single-room offers and foreign towns are dropped here (not just
    # via classify_layout / the hard filters downstream), using the
    # shared detectors every other source uses.
    if extract.is_single_room_offer(title, text) or extract.is_foreign_location(
        title, text
    ):
        return None
    # Garsonka (including prefixed forms) is excluded layout — the same
    # unanchored check classify_layout applies first.
    if re.search(r"gar[sz][oó]n|\bštúdio\b|\bstudio\b", text, re.IGNORECASE):
        return None
    # Facebook posts often have no clean title line; keep the first
    # line but mark the source in the title for the dashboard.
    if not re.search(r"\d\s*\+|\d-izb|2i|3i|garzónka|byt", title, re.IGNORECASE):
        title = f"[{kind.split('_')[1]}] {title}"

    layout_class, layout_raw = extract.classify_layout(title, text)
    available_from, immediately, unknown = extract.detect_availability(title, text)
    total_price, services = extract.detect_total_price(price, text)
    amenities = extract.detect_amenities(text)

    normalised = re.sub(r"\s+", " ", text.lower()).strip()
    listing_id = hashlib.sha1(normalised.encode("utf-8")).hexdigest()[:12]

    return Listing(
        id=listing_id,
        source=kind,
        title=title,
        url=url.strip() or "(pasted from Facebook — no URL)",
        price=price,
        total_price=total_price,
        services=services,
        area=extract.detect_area(text),
        rooms=None,
        layout_raw=layout_raw,
        layout_class=layout_class,
        district=extract.detect_district(title, text),
        furnished=extract.detect_furnished(title, text),
        available_from=available_from,
        available_immediately=immediately,
        availability_unknown=unknown,
        image_url=None,
        category="Facebook post",
        description=text,
        balcony=amenities["balcony"],
        elevator=amenities["elevator"],
        parking=amenities["parking"],
        posted_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
