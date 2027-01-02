"""Notify stored listings that have not been Discord-notified yet.

Scrape runs store new listings first and only notify after the store
has been pushed (see ``scripts/notify_pending.py`` in the workflow and
``run_facebook.bat``). The ``notified_at`` claim recorded here is what
stops two overlapping runs from notifying the same flat twice: a
pending entry is claimed only after its message was actually sent, and
the claim is pushed before the next run can pick the entry up. Entries
whose send failed (or fell past ``discord_max_per_run``) stay pending
and are retried by the next invocation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .config import AppConfig, load_config
from .models import Listing
from .notify import notify_discord_detailed
from .store import DEFAULT_LISTINGS_PATH, load_listings, save_listings


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def backfill_notified_claims(
    listings_path: str | Path = DEFAULT_LISTINGS_PATH,
) -> dict:
    """Claim every ``is_new`` entry as already notified, without sending.

    One-time rollout step for stores written before ``notified_at``
    existed: their ``is_new`` entries were already Discord-notified
    by the in-run notification, so claiming them at ``first_seen``
    (falling back to now) prevents the first ``notify_pending`` run
    from re-sending the whole backlog. Idempotent.
    """

    payload = load_listings(listings_path)
    now = _now_iso()
    claimed = 0
    for raw in payload.get("listings", []):
        if isinstance(raw, dict) and raw.get("is_new") and not raw.get("notified_at"):
            raw["notified_at"] = raw.get("first_seen") or now
            raw["is_new"] = False
            claimed += 1
    if claimed:
        payload["updated_at"] = now
        save_listings(listings_path, payload)
    return {"backfilled": claimed, "changed": claimed > 0}


def notify_pending_listings(
    listings_path: str | Path = DEFAULT_LISTINGS_PATH,
    config: AppConfig | None = None,
    *,
    notify_fn=None,
) -> dict:
    """Notify every stored ``is_new`` listing with no ``notified_at``.

    Returns a summary dict; ``changed`` is True only when at least one
    notification went out and the claim was written back to the store.
    ``notify_fn`` defaults to :func:`notify_discord_detailed` and must
    return the subset of listings actually sent.
    """

    config = config or load_config()
    if not config.discord_enabled:
        return {"pending": 0, "notified": 0, "notified_keys": [], "changed": False}

    payload = load_listings(listings_path)
    pending: list[Listing] = []
    for raw in payload.get("listings", []):
        if isinstance(raw, dict) and raw.get("is_new") and not raw.get("notified_at"):
            try:
                pending.append(Listing.from_dict(raw))
            except (KeyError, TypeError):
                continue
    if not pending:
        return {"pending": 0, "notified": 0, "notified_keys": [], "changed": False}

    sent = (notify_fn or notify_discord_detailed)(
        pending, max_per_run=config.discord_max_per_run
    )
    sent_keys = {item.key for item in sent if hasattr(item, "key")}
    if not sent_keys:
        return {
            "pending": len(pending),
            "notified": 0,
            "notified_keys": [],
            "changed": False,
        }

    now = _now_iso()
    for raw in payload.get("listings", []):
        if isinstance(raw, dict) and f"{raw.get('source')}:{raw.get('id')}" in sent_keys:
            raw["notified_at"] = now
            raw["is_new"] = False
    payload["updated_at"] = now
    save_listings(listings_path, payload)
    return {
        "pending": len(pending),
        "notified": len(sent_keys),
        "notified_keys": sorted(sent_keys),
        "changed": True,
    }
