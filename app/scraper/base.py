"""Shared polite HTTP fetching for scrapers."""

from __future__ import annotations

import time

import httpx

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


class ScraperError(RuntimeError):
    """Raised when a source cannot be fetched or parsed."""


def fetch_html(url: str, timeout: int = 30, retries: int = 3) -> str:
    """Fetch a page with browser-like headers and simple retries.

    One request per page, called with a delay between pages by the
    scraper, to avoid hammering the source site.
    """

    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "sk-SK,sk;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml",
    }
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                response.encoding = response.encoding or "utf-8"
                return response.text
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(2 * attempt)
    raise ScraperError(f"Failed to fetch {url}: {last_error}") from last_error
