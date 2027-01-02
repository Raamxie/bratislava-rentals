"""JSON persistence.

data/listings.json is the canonical store (it is what GitHub Actions
will commit in Phase 3). data/user_state.json holds local-only
saved/hidden ids and is gitignored.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .models import Listing

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LISTINGS_PATH = PROJECT_ROOT / "data" / "listings.json"
DEFAULT_STATE_PATH = PROJECT_ROOT / "data" / "user_state.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_listings(path: str | Path = DEFAULT_LISTINGS_PATH) -> dict:
    path = Path(path)
    if not path.exists():
        return {"updated_at": None, "listings": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"updated_at": None, "listings": []}
    if not isinstance(data, dict) or not isinstance(data.get("listings"), list):
        return {"updated_at": None, "listings": []}
    return data


def save_listings(path: str | Path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def merge_listings(
    existing: dict,
    fresh: list[Listing],
    path: str | Path = DEFAULT_LISTINGS_PATH,
    prune_keys: set[str] | frozenset[str] | None = None,
) -> tuple[dict, list[str]]:
    """Merge freshly fetched (already filtered + scored) listings.

    Preserves first_seen, marks genuinely new keys, refreshes last_seen.
    Keys in ``prune_keys`` (e.g. listings verified dead in this run) are
    dropped from the store even if they were stored previously.
    Returns (new_payload, new_listing_keys). Keys (``source:id``) are
    returned rather than bare ids, since ids can collide across sources.
    """

    now = _now_iso()
    prune_keys = prune_keys or set()
    by_key: dict[str, dict] = {}
    for raw in existing.get("listings", []):
        try:
            key = f"{raw['source']}:{raw['id']}"
        except (KeyError, TypeError):
            continue
        if key not in prune_keys:
            by_key[key] = raw

    new_keys: list[str] = []
    for listing in fresh:
        previous = by_key.get(listing.key)
        if previous is None:
            listing.first_seen = now
            listing.last_seen = now
            listing.is_new = True
            listing.notified_at = None
            new_keys.append(listing.key)
        else:
            listing.first_seen = previous.get("first_seen") or now
            listing.last_seen = now
            listing.is_new = False
            # Carry the notification claim over: the fresh record
            # overwrites the stored one below, so without this every
            # refresh would look un-notified again.
            listing.notified_at = previous.get("notified_at")
        by_key[listing.key] = listing.to_dict()

    payload = {"updated_at": now, "listings": sorted(by_key.values(), key=lambda item: -item.get("score", 0))}
    save_listings(path, payload)
    return payload, new_keys


def get_listings(path: str | Path = DEFAULT_LISTINGS_PATH) -> list[Listing]:
    return [Listing.from_dict(raw) for raw in load_listings(path).get("listings", [])]


def load_user_state(path: str | Path = DEFAULT_STATE_PATH) -> dict[str, list[str]]:
    path = Path(path)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {
                "saved": list(data.get("saved", [])),
                "hidden": list(data.get("hidden", [])),
            }
        except (json.JSONDecodeError, OSError):
            pass
    return {"saved": [], "hidden": []}


def save_user_state(path: str | Path, state: dict[str, list[str]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def toggle_state(path: str | Path, listing_id: str, kind: str) -> dict[str, list[str]]:
    """Toggle a listing id in 'saved' or 'hidden'. Returns updated state."""

    if kind not in ("saved", "hidden"):
        raise ValueError(f"Unknown state kind: {kind}")
    state = load_user_state(path)
    values = state[kind]
    if listing_id in values:
        values.remove(listing_id)
    else:
        values.append(listing_id)
    save_user_state(path, state)
    return state
