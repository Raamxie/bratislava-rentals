"""Client for the Discord forum Worker (see worker/README.md).

The Worker holds the bot token; this module only talks to it over HTTP.
All calls are best-effort: when FORUM_PROXY_URL is unset (or the Worker
errors) the dashboard still works, just without a Discord post.
"""

from __future__ import annotations

import os

import httpx


def _proxy_url(proxy_url: str | None = None) -> str:
    return (proxy_url or os.environ.get("FORUM_PROXY_URL", "")).strip()


def post_favourite(
    source: str,
    listing_id: str,
    proxy_url: str | None = None,
    timeout: float = 10.0,
) -> dict | None:
    """Ask the Worker to create a forum post for source:id.

    Returns the parsed JSON response (with ``thread_url``) or None when the
    proxy is not configured or the request fails.
    """

    url = _proxy_url(proxy_url)
    if not url:
        return None
    try:
        response = httpx.post(
            f"{url.rstrip('/')}/favourite",
            json={"source": source, "id": listing_id},
            timeout=timeout,
        )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPError:
        return None
    return data if isinstance(data, dict) else None


def check_updates(
    proxy_url: str | None = None,
    secret: str | None = None,
    timeout: float = 30.0,
) -> dict | None:
    """Ask the Worker to diff saved listings and post follow-up messages.

    Requires FORUM_PROXY_SECRET in the environment (or ``secret``). Returns
    the parsed JSON summary or None when unconfigured / on error.
    """

    url = _proxy_url(proxy_url)
    token = (secret or os.environ.get("FORUM_PROXY_SECRET", "")).strip()
    if not url or not token:
        return None
    try:
        response = httpx.post(
            f"{url.rstrip('/')}/internal/check-updates",
            headers={"X-Proxy-Secret": token},
            timeout=timeout,
        )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPError:
        return None
    return data if isinstance(data, dict) else None
