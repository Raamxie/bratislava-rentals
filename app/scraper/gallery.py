"""Detail-page gallery enrichment for UnitedClassifieds sites.

nehnutelnosti.sk and reality.sk share the UnitedClassifieds backend.
Their search JSON-LD only carries a single (often tiny, e.g. 268x206)
thumbnail, but the detail page's JSON-LD ``Product`` node lists the
full gallery as signed original-resolution URLs. ``enrich_with_gallery``
replaces the thumbnail-only ``image_urls`` with that gallery; callers
fetch it only for listings that are new to the store, so already-stored
listings are not re-fetched every run.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import replace

from ..config import SearchConfig
from ..models import Listing
from .base import ScraperError, fetch_html

_LD_JSON_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL
)


def extract_detail_image_urls(html_text: str) -> list[str]:
    """All image URLs from JSON-LD ``image`` lists, in document order.

    Handles both shapes seen in the wild: plain URL strings and
    ``ImageObject`` dicts (``url``/``@id``). Deduplicated; HTML entities
    (``&amp;`` in signed query strings) are unescaped.
    """

    urls: list[str] = []
    for block in _LD_JSON_RE.findall(html_text):
        for strict in (True, False):
            try:
                data = json.loads(block, strict=strict)
                break
            except json.JSONDecodeError:
                data = None
        if data is None:
            continue

        def walk(node: object) -> None:
            if isinstance(node, dict):
                image = node.get("image")
                if isinstance(image, list):
                    for entry in image:
                        url = None
                        if isinstance(entry, str):
                            url = entry
                        elif isinstance(entry, dict):
                            url = entry.get("url") or entry.get("@id")
                        if isinstance(url, str) and url:
                            unescaped = html.unescape(url)
                            if unescaped not in urls:
                                urls.append(unescaped)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(data)
    return urls


def enrich_with_gallery(html_text: str, listing: Listing) -> Listing:
    """Replace a listing's photos with the detail gallery, if any."""

    urls = extract_detail_image_urls(html_text)
    if not urls:
        return listing
    return replace(listing, image_url=urls[0], image_urls=urls)


def fetch_gallery(listing: Listing, config: SearchConfig) -> Listing:
    """Fetch one detail page and enrich its gallery; fall back unchanged."""

    try:
        html_text = fetch_html(listing.url, timeout=config.request_timeout)
    except ScraperError:
        return listing
    return enrich_with_gallery(html_text, listing)
