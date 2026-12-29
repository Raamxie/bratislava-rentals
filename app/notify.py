"""Discord webhook notifications (Phase 1: ready, but disabled by default).

Set DISCORD_WEBHOOK_URL in .env (local) or as a GitHub Actions secret.
Only new matches are sent, capped per run to avoid spam.
"""

from __future__ import annotations

import os

import httpx

from .models import Listing


def _embed_for(listing: Listing) -> dict:
    fields = [
        {"name": "Price", "value": f"€{listing.price:g}/mo" if listing.price is not None else "?", "inline": True},
    ]
    if listing.total_price is not None:
        fields.append({"name": "All-in", "value": f"€{listing.total_price:g}", "inline": True})
    if listing.district:
        fields.append({"name": "District", "value": listing.district, "inline": True})
    if listing.layout_raw:
        fields.append({"name": "Layout", "value": listing.layout_raw, "inline": True})
    elif listing.rooms is not None:
        fields.append({"name": "Rooms", "value": str(listing.rooms), "inline": True})
    if listing.area is not None:
        fields.append({"name": "Area", "value": f"{listing.area:g} m²", "inline": True})
    if listing.available_immediately:
        fields.append({"name": "Available", "value": "now", "inline": True})
    elif listing.available_from:
        fields.append({"name": "Available", "value": listing.available_from, "inline": True})
    if listing.reasons:
        fields.append({"name": "Why it matches", "value": " • ".join(listing.reasons[:4]), "inline": False})
    embed: dict = {
        "title": listing.title[:250],
        "url": listing.url,
        "color": 0x2E7D32,
        "fields": fields,
    }
    if listing.image_url:
        embed["image"] = {"url": listing.image_url}
    embed["footer"] = {"text": f"Score {listing.score} • {listing.source}"}
    return embed


def notify_discord(listings: list[Listing], max_per_run: int = 5, webhook_url: str | None = None) -> int:
    """Send embeds for up to max_per_run listings. Returns number sent."""

    url = webhook_url or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url or not listings:
        return 0
    sent = 0
    for listing in listings[:max_per_run]:
        try:
            with httpx.Client(timeout=15) as client:
                response = client.post(url, json={"embeds": [_embed_for(listing)]})
                response.raise_for_status()
            sent += 1
        except httpx.HTTPError:
            continue
    return sent
