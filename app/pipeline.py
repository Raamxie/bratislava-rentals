"""Orchestrate one search run: scrape -> filter -> score -> store -> notify."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from .config import AppConfig, load_config
from .dedupe import dedupe_listings, drop_duplicates_against, prune_stored_duplicates
from .filters import filter_listings, refilter_stored_listings
from .models import Listing
from .notify import notify_discord, notify_scraper_errors
from .scoring import score_all
from .scraper import (
    BazosScraper,
    BezrealitkyScraper,
    NehnutelnostiScraper,
    RealityScraper,
    ToprealityScraper,
    normalize_detail_url,
)
from .scraper.base import ScraperError
from .scraper.topreality import detail_slug as topreality_detail_slug
from .scraper.gallery import fetch_gallery
from .store import (
    DEFAULT_LISTINGS_PATH,
    DEFAULT_STATE_PATH,
    load_listings,
    load_user_state,
    merge_listings,
)
from .verify import verify_listings

# A stored listing verified alive within this window is not pruned on a
# single "dead" verdict: detail-page checks flap (e.g. topreality.sk
# redirects between its legacy and Next.js detail URLs, and sometimes
# 404s one generation while the other is live). Pruning it would make
# the next run re-add and re-notify the same flat as new. Genuinely
# removed ads stop verifying alive, so the grace expires and they are
# pruned on a later dead verdict.
_DEAD_PRUNE_GRACE_SECONDS = 3600


def _recently_verified_alive(existing: dict, key: str) -> bool:
    for raw in existing.get("listings", []):
        if isinstance(raw, dict) and f"{raw.get('source')}:{raw.get('id')}" == key:
            verified_at = raw.get("verified_at")
            if not raw.get("verified") or not isinstance(verified_at, str):
                return False
            try:
                seen_at = datetime.fromisoformat(verified_at)
            except ValueError:
                return False
            if seen_at.tzinfo is None:
                seen_at = seen_at.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - seen_at).total_seconds() <= _DEAD_PRUNE_GRACE_SECONDS
    return False


# Reality last: agencies cross-post, so existing sources win dedupe ties.
_SCRAPERS = {
    "nehnutelnosti": NehnutelnostiScraper,
    "bazos": BazosScraper,
    "bezrealitky": BezrealitkyScraper,
    "topreality": ToprealityScraper,
    "reality": RealityScraper,
}


def default_scrapers(config: AppConfig) -> list:
    """Enabled scrapers in a fixed order (nehnutelnosti first: richer data)."""

    return [
        cls()
        for name, cls in _SCRAPERS.items()
        if config.sources.get(name, False)
    ]


def run_search(
    config: AppConfig | None = None,
    listings_path: str | Path = DEFAULT_LISTINGS_PATH,
    notify: bool = False,
    scrapers: list | None = None,
) -> dict:
    """Run all scrapers, keep matches, persist them, optionally notify.

    Notification is off by default: production entry points store the
    run first and notify via ``app.notify_pending`` only after the
    store has been pushed, so overlapping runs cannot both notify the
    same flat. ``notify=True`` keeps the legacy in-run notification
    for tests and manual use. A failing source is reported in the
    summary but does not abort the whole run. Returns a
    JSON-serialisable summary dict, including ``new_keys``.
    """

    config = config or load_config()
    scrapers = scrapers if scrapers is not None else default_scrapers(config)
    do_notify = notify

    fetched: list[Listing] = []
    errors: list[str] = []
    for scraper in scrapers:
        try:
            fetched.extend(scraper.fetch(config.search))
        except ScraperError as exc:
            errors.append(f"{getattr(scraper, 'name', scraper)}: {exc}")

    # Re-check the stored set against the current layout/city rules so
    # entries stored before those rules tightened (garsonkas, single
    # rooms, foreign towns) are pruned even when not re-fetched.
    # Saved favourites are protected.
    saved_ids = set(load_user_state(DEFAULT_STATE_PATH).get("saved", []))
    existing, pruned_keys = refilter_stored_listings(
        load_listings(listings_path), config.search, config.scoring, saved_ids
    )
    # Migrate stored topreality ids (numeric ``-r<id>`` / Next.js token)
    # to the canonical URL slug before dedupe/merge, so the first run
    # after the slug-id change refreshes the stored copies instead of
    # storing (and notifying) every topreality flat as new. Runs after
    # refilter so saved-favourite protection still matches the old ids.
    for raw in existing.get("listings", []):
        if isinstance(raw, dict) and raw.get("source") == "topreality" and raw.get("url"):
            slug = topreality_detail_slug(str(raw["url"]))
            if slug and slug != raw.get("id"):
                raw["id"] = slug
    existing_listings: list[Listing] = []
    for raw in existing.get("listings", []):
        if isinstance(raw, dict):
            try:
                existing_listings.append(Listing.from_dict(raw))
            except (KeyError, TypeError):
                continue
    existing_keys = {item.key for item in existing_listings}
    # Self-heal duplicates already stored (e.g. seeded before the
    # cross-run guard existed): keep the earliest copy, prune the rest.
    _, stored_duplicate_keys = prune_stored_duplicates(existing_listings)
    if stored_duplicate_keys:
        pruned_keys = set(pruned_keys) | set(stored_duplicate_keys)

    # Same-batch dedupe, then drop cross-posts of listings already
    # stored (e.g. the bazos copy arriving after the nehnutelnosti one).
    candidates = drop_duplicates_against(
        dedupe_listings(filter_listings(fetched, config.search)),
        existing_listings,
    )
    checked = dead = unverified = 0
    dead_keys: set[str] = set()
    if config.search.verify_enabled:
        kept, checked, dead, unverified = verify_listings(
            candidates,
            timeout=config.search.verify_timeout,
            concurrency=config.search.verify_concurrency,
        )
        kept_keys = {k.key for k in kept}
        dead_keys = {
            item.key
            for item in candidates
            if item.key not in kept_keys and not _recently_verified_alive(existing, item.key)
        }
    else:
        kept = candidates

    # Detail-page galleries (full-resolution photos) are worth one
    # extra polite fetch only for listings that are new to the store.
    if config.search.enrich_detail_gallery:
        enriched: list[Listing] = []
        for item in kept:
            if item.source in ("nehnutelnosti", "reality") and item.key not in existing_keys:
                if config.search.delay_seconds > 0:
                    time.sleep(config.search.delay_seconds)
                item = fetch_gallery(item, config.search)
            enriched.append(item)
        kept = enriched

    scored = score_all(kept, config.search, config.scoring)
    # Fix legacy stored bazos links (www host 404s) even when the ad has
    # fallen off the fetched pages; fresh copies overwrite them anyway.
    for raw in existing.get("listings", []):
        if isinstance(raw, dict) and raw.get("source") == "bazos" and raw.get("url"):
            raw["url"] = normalize_detail_url(str(raw["url"]))
    payload, new_keys = merge_listings(
        existing, scored, listings_path, prune_keys=dead_keys | pruned_keys
    )
    new_set = set(new_keys)
    new_listings = [item for item in scored if item.key in new_set]

    notified = 0
    if do_notify and new_listings:
        notified = notify_discord(new_listings, max_per_run=config.discord_max_per_run)

    if errors:
        # One alert per run, even though the run continues with the
        # sources that succeeded. Parse errors usually mean a source
        # changed its results-page structure; fetch errors mean it
        # stayed unreachable after retries.
        notify_scraper_errors(errors)

    return {
        "fetched": len(fetched),
        "kept": len(scored),
        "new": len(new_keys),
        "new_keys": new_keys,
        "notified": notified,
        "verified": checked,
        "dead_removed": dead,
        "unverified": unverified,
        "total_stored": len(payload["listings"]),
        "updated_at": payload["updated_at"],
        "errors": errors,
    }
