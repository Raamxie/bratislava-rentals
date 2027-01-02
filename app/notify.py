"""Discord webhook notifications.

Set DISCORD_WEBHOOK_URL in .env (local) or as a GitHub Actions secret.
Only new matches are sent (callers pass only listings whose source:id
key was not already stored). Each offer is sent as its own message, so
it can be replied to individually, and transient failures (429 / 5xx /
network errors) are retried, so one bad message does not drop the
rest. Offer messages are sent silently (``SUPPRESS_NOTIFICATIONS``,
``flags: 4096``) so nobody gets pinged per offer; once every offer has
been posted, a single non-silent ``@everyone`` summary message pings
the channel instead. Structured fields only: raw descriptions (which
can contain phone numbers) are never posted.

Discord embeds carry a single ``image``, so a listing with several
photos is posted as a main embed (fields + first photo) followed by
one image-only embed per extra photo, up to
``_MAX_PHOTOS_PER_LISTING`` photos per listing — all within that
offer's single message.
"""

from __future__ import annotations

import os
import sys
import time

import httpx

from .models import Listing

_MAX_ATTEMPTS = 5
# Discord can hand back very large Retry-After values (minutes) on a
# rate-limited webhook. Sleeping them verbatim stalls the whole
# pipeline for that long -- and every queued scrape run behind it is
# cancelled -- while a capped wait with more attempts usually gets
# through once the burst passes.
_MAX_RETRY_DELAY = 60.0
_MAX_PHOTOS_PER_LISTING = 3
# Discord MessageFlags.SUPPRESS_NOTIFICATIONS (1 << 12): the message
# appears in the channel but triggers no push/desktop notifications.
_FLAG_SUPPRESS_NOTIFICATIONS = 4096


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
    photos = listing.all_image_urls()
    if photos:
        embed["image"] = {"url": photos[0]}
    embed["footer"] = {"text": f"Score {listing.score} • {listing.source}"}
    return embed


def _gallery_embed_for(listing: Listing, image_url: str) -> dict:
    """Image-only continuation embed for an extra photo of a listing."""

    return {
        "title": listing.title[:250],
        "url": listing.url,
        "color": 0x2E7D32,
        "image": {"url": image_url},
        "footer": {"text": f"Score {listing.score} • {listing.source}"},
    }


def _embeds_for(listing: Listing) -> list[dict]:
    """Main embed plus one image-only embed per extra photo (max 3 photos)."""

    embeds = [_embed_for(listing)]
    for url in listing.all_image_urls()[1:_MAX_PHOTOS_PER_LISTING]:
        embeds.append(_gallery_embed_for(listing, url))
    return embeds


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        try:
            return min(_MAX_RETRY_DELAY, max(0.0, float(response.headers.get("Retry-After", ""))))
        except (TypeError, ValueError):
            pass
    return min(_MAX_RETRY_DELAY, float(2**attempt))


def _send_payload(client: httpx.Client, url: str, payload: dict) -> bool:
    """POST one webhook payload; retry 429/5xx and network errors.

    Returns success.
    """

    for attempt in range(_MAX_ATTEMPTS):
        try:
            response = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            if attempt + 1 < _MAX_ATTEMPTS:
                delay = _retry_delay(None, attempt)
                print(
                    f"Discord webhook request failed ({exc}); "
                    f"retrying in {delay:g}s (attempt {attempt + 1}/{_MAX_ATTEMPTS}).",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
            print(f"Discord webhook request failed: {exc}", file=sys.stderr)
            return False
        if response.status_code < 400:
            return True
        if response.status_code == 429 or response.status_code >= 500:
            if attempt + 1 < _MAX_ATTEMPTS:
                delay = _retry_delay(response, attempt)
                print(
                    f"Discord webhook returned HTTP {response.status_code}; "
                    f"retrying in {delay:g}s (attempt {attempt + 1}/{_MAX_ATTEMPTS}).",
                    file=sys.stderr,
                )
                time.sleep(delay)
                continue
        print(f"Discord webhook rejected message (HTTP {response.status_code}).", file=sys.stderr)
        return False
    return False


def _send_message(
    client: httpx.Client, url: str, embeds: list[dict], *, silent: bool = False
) -> bool:
    """POST one message (one offer's embeds). Returns success.

    Silent messages suppress notifications and disable all mention
    parsing, so a listing title can never ping anyone.
    """

    payload: dict = {"embeds": embeds}
    if silent:
        payload["flags"] = _FLAG_SUPPRESS_NOTIFICATIONS
        payload["allowed_mentions"] = {"parse": []}
    return _send_payload(client, url, payload)


def _send_ping(client: httpx.Client, url: str, sent_listings: list[Listing]) -> None:
    """One non-silent ``@everyone`` summary, after all offers are posted."""

    counts: dict[str, int] = {}
    for item in sent_listings:
        counts[item.source] = counts.get(item.source, 0) + 1
    breakdown = ", ".join(f"{count} × {source}" for source, count in counts.items())
    noun = "offer" if len(sent_listings) == 1 else "offers"
    content = (
        f"@everyone — {len(sent_listings)} new {noun} posted above "
        f"({breakdown}). Reply to an offer to claim it."
    )
    _send_payload(
        client,
        url,
        {
            "content": content,
            "allowed_mentions": {"parse": ["everyone"]},
        },
    )


def notify_discord_detailed(
    listings: list[Listing],
    max_per_run: int | None = None,
    webhook_url: str | None = None,
) -> list[Listing]:
    """Send one silent message per listing, then one ``@everyone`` ping.

    Returns the listings whose offer message was actually sent (the
    ping is not counted). ``max_per_run`` caps how many listings are
    posted; ``None`` or a value <= 0 means no cap (all new offers).
    No ping is sent if no offer posted successfully.
    """

    url = webhook_url or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url or not listings:
        return []
    selected = listings if max_per_run is None or max_per_run <= 0 else listings[:max_per_run]
    sent_listings: list[Listing] = []
    with httpx.Client(timeout=15) as client:
        for item in selected:
            if _send_message(client, url, _embeds_for(item), silent=True):
                sent_listings.append(item)
        if sent_listings:
            _send_ping(client, url, sent_listings)
    return sent_listings


def notify_discord(
    listings: list[Listing],
    max_per_run: int | None = None,
    webhook_url: str | None = None,
) -> int:
    """Send new listings to Discord and return how many offers were sent."""

    return len(notify_discord_detailed(listings, max_per_run, webhook_url))


def notify_scraper_errors(errors: list[str], webhook_url: str | None = None) -> bool:
    """Post one alert listing every scraper error from a run.

    This is an ops alert, not a listing notification: it fires
    independently of ``discord_enabled`` whenever a webhook is
    configured. Parse errors (``No ... found``) usually mean a source
    changed its results-page structure; fetch errors mean the source
    stayed unreachable after ``fetch_html``'s retries. Returns whether
    the alert was delivered.
    """

    url = webhook_url or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url or not errors:
        return False
    description = "\n".join(f"• {error}" for error in errors)[:1900]
    if any(error.split(":", 1)[-1].strip().startswith("No ") for error in errors):
        description += (
            "\n\nA results-page structure may have changed upstream — "
            "check the affected parser."
        )
    else:
        description += "\n\nSource unreachable after retries — may be down or blocking requests."
    embed = {
        "title": "⚠️ Scraper failure — check upstream sites",
        "description": description,
        "color": 0xC62828,
        "footer": {"text": "bratislava-rentals • run_search"},
    }
    with httpx.Client(timeout=15) as client:
        return _send_message(client, url, [embed])
