"""Verify that listing detail pages are still live before showing them.

Index pages can list ads that have already been removed (bazos.sk
returns a 703-byte "404 stránka nenájdená" page for those). Verification
fetches only the first bytes of each detail page and classifies it:

- ``"alive"``   — HTTP 200 and the body is not a not-found page.
- ``"dead"``    — HTTP 404/410, or a 200 body that is a not-found page.
- ``"unknown"`` — network error, timeout, 5xx, 403/429, ... Transient
  failures never drop a listing: it stays in the store, unchecked.

Facebook imports are skipped (pasted text, not a scraped page).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

import re

import httpx

from .models import Listing
from .scraper.base import USER_AGENT

_READ_LIMIT = 16384
_DEAD_MARKERS = (
    "404 stránka nenájdená",
    "stránka nenájdená",
    "404 page not found",
    "page not found",
    "inzerát bol odstránený",
    "inzerát bol zrušený",
    "reklama bola odstránená",
    "tento inzerát už nie je dostupný",
    "this listing has expired",
    "this listing is no longer available",
    "listing has been removed",
)


_DETAIL_URL_RE = re.compile(r"(?:/detail/[^/]|-r\d+\.html)")


def _is_detail_url(url: str) -> bool:
    """True for a listing detail page (as opposed to an index/search page).

    Covers the two generations of topreality.sk detail URLs —
    ``/<slug>-r<id>.html`` and ``/detail/<slug>/<token>/`` — which
    redirect to each other while the site migrates.
    """

    return bool(_DETAIL_URL_RE.search(urlsplit(url).path))


def _redirected_to_other_page(requested_url: str, final_url: str) -> bool:
    """True when a fetch landed on a different, non-detail page.

    reality.sk returns 200 for bogus detail IDs but redirects to the
    ``/byty/`` index, which looks alive by status alone. Scheme and
    trailing-slash differences are not a redirect to another page.

    A redirect to *another detail URL* on the same host is not dead:
    topreality.sk serves the legacy ``-r<id>.html`` URL and the
    Next.js ``/detail/<slug>/<token>/`` URL interchangeably, so a
    legacy URL 302ing to its Next.js twin (or back) is the same live
    ad, not a removed one. Marking those dead pruned stored listings
    and re-notified them as new on the next run.
    """

    requested = urlsplit(requested_url)
    final = urlsplit(final_url)
    if (final.netloc, final.path.rstrip("/")) == (
        requested.netloc,
        requested.path.rstrip("/"),
    ):
        return False
    return final.netloc != requested.netloc or not _is_detail_url(final_url)


def looks_dead(status: int, body_prefix: str) -> bool:
    """Pure dead-page test on an HTTP status and the first bytes of a body."""

    if status in (404, 410):
        return True
    if status != 200:
        return False
    lowered = (body_prefix or "").lower()
    return any(marker in lowered for marker in _DEAD_MARKERS)


def verify_url(url: str, *, timeout: float = 15.0) -> str:
    """Classify one URL as ``"alive"``, ``"dead"`` or ``"unknown"``."""

    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "sk-SK,sk;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml",
    }
    for attempt in range(2):
        try:
            with httpx.Client(
                headers=headers, timeout=timeout, follow_redirects=True
            ) as client:
                with client.stream("GET", url) as response:
                    if response.status_code in (404, 410):
                        return "dead"
                    if response.status_code != 200:
                        if attempt == 0 and response.status_code >= 500:
                            time.sleep(1)
                            continue
                        return "unknown"
                    if _redirected_to_other_page(url, str(response.url)):
                        return "dead"
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        chunks.append(chunk)
                        total += len(chunk)
                        if total >= _READ_LIMIT:
                            break
                    prefix = b"".join(chunks).decode("utf-8", errors="replace")
                    return "dead" if looks_dead(200, prefix) else "alive"
        except httpx.HTTPError:
            if attempt == 0:
                time.sleep(1)
                continue
            return "unknown"
    return "unknown"


def _is_verifiable(listing: Listing) -> bool:
    return listing.url.startswith(("http://", "https://")) and not listing.source.startswith(
        "facebook"
    )


def verify_listings(
    listings: list[Listing],
    *,
    timeout: float = 15.0,
    concurrency: int = 5,
) -> tuple[list[Listing], int, int, int]:
    """Check each verifiable listing; drop dead ones, keep unknown ones.

    Returns ``(kept, checked, dead, unknown)``. Kept listings keep their
    input order; ``verified``/``verified_at`` are set on checked ones.
    """

    checked_now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    indexes = [i for i, item in enumerate(listings) if _is_verifiable(item)]
    results: dict[int, str] = {}
    if indexes:
        workers = max(1, min(concurrency, len(indexes)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for index, status in zip(
                indexes, pool.map(lambda i: verify_url(listings[i].url, timeout=timeout), indexes)
            ):
                results[index] = status

    kept: list[Listing] = []
    dead = unknown = 0
    for index, item in enumerate(listings):
        status = results.get(index)
        if status is None:
            kept.append(item)
            continue
        if status == "dead":
            dead += 1
            continue
        item.verified = status == "alive"
        item.verified_at = checked_now if status == "alive" else None
        if status == "unknown":
            unknown += 1
            item.verified = None
        kept.append(item)
    return kept, len(results), dead, unknown
