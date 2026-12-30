"""Discord webhook notifications.

Set DISCORD_WEBHOOK_URL in .env (local) or as a GitHub Actions secret.
Only new matches are sent (callers pass only listings whose source:id
key was not already stored). Embeds are batched — up to Discord's limit
of 10 per message — and transient failures (429 / 5xx / network errors)
are retried, so one bad batch does not drop the rest. Structured fields
only: raw descriptions (which can contain phone numbers) are never posted.
"""

from __future__ import annotations

import os
import sys
import time

import httpx

from .models import Listing

_MAX_EMBEDS_PER_MESSAGE = 10
_MAX_ATTEMPTS = 3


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


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        try:
            return max(0.0, float(response.headers.get("Retry-After", "")))
        except (TypeError, ValueError):
            pass
    return float(2**attempt)


def _send_batch(client: httpx.Client, url: str, embeds: list[dict]) -> bool:
    """POST one batch; retry 429/5xx and network errors. Returns success."""

    for attempt in range(_MAX_ATTEMPTS):
        try:
            response = client.post(url, json={"embeds": embeds})
        except httpx.HTTPError as exc:
            if attempt + 1 < _MAX_ATTEMPTS:
                time.sleep(_retry_delay(None, attempt))
                continue
            print(f"Discord webhook request failed: {exc}", file=sys.stderr)
            return False
        if response.status_code < 400:
            return True
        if response.status_code == 429 or response.status_code >= 500:
            if attempt + 1 < _MAX_ATTEMPTS:
                time.sleep(_retry_delay(response, attempt))
                continue
        print(f"Discord webhook rejected batch (HTTP {response.status_code}).", file=sys.stderr)
        return False
    return False


def notify_discord(
    listings: list[Listing],
    max_per_run: int | None = None,
    webhook_url: str | None = None,
) -> int:
    """Send embeds for listings, in batches of up to 10. Returns embeds sent.

    ``max_per_run`` caps how many listings are posted; ``None`` or a value
    <= 0 means no cap (all new offers).
    """

    url = webhook_url or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url or not listings:
        return 0
    selected = listings if max_per_run is None or max_per_run <= 0 else listings[:max_per_run]
    sent = 0
    with httpx.Client(timeout=15) as client:
        for start in range(0, len(selected), _MAX_EMBEDS_PER_MESSAGE):
            batch = [_embed_for(item) for item in selected[start:start + _MAX_EMBEDS_PER_MESSAGE]]
            if _send_batch(client, url, batch):
                sent += len(batch)
    return sent
