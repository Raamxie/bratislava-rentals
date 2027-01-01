"""Load search criteria from config.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


@dataclass
class SearchConfig:
    city: str = "Bratislava"
    max_price: float = 1000.0
    max_total_price: float = 1000.0
    districts: list[str] = field(default_factory=list)
    max_available_from: str | None = "2027-03-01"
    min_area: float | None = None
    furnished: str = "preferred"  # hard | preferred | any
    pages: int = 2
    delay_seconds: float = 1.5
    request_timeout: int = 30
    # Re-extract bazos listings from their detail pages' full text
    # instead of the truncated card snippets (one extra fetch each).
    enrich_bazos_detail: bool = True
    # For new nehnutelnosti/reality listings only, fetch the detail
    # page to replace the search thumbnail with the full gallery.
    enrich_detail_gallery: bool = True
    # Verify each kept listing's detail page is still live before storing.
    verify_enabled: bool = True
    verify_concurrency: int = 5
    verify_timeout: int = 15


@dataclass
class AppConfig:
    search: SearchConfig = field(default_factory=SearchConfig)
    # Which automated scrapers to run, e.g. {nehnutelnosti: true, bazos: true}.
    # Facebook is NOT run here: it uses the local, logged-in collector
    # (app/facebook_collector.py, scripts/fb_collect.py).
    sources: dict[str, bool] = field(
        default_factory=lambda: {
            "nehnutelnosti": True,
            "bazos": True,
            "bezrealitky": True,
            "topreality": True,
            "reality": True,
        }
    )
    # Joined groups for the local Facebook collector (audited 2026-12-29).
    facebook_groups: list[str] = field(default_factory=list)
    discord_enabled: bool = False
    discord_max_per_run: int = 5
    scoring: dict[str, int] = field(default_factory=dict)


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    search_raw = raw.get("search", {}) or {}
    search = SearchConfig(
        city=str(search_raw.get("city", "Bratislava")),
        max_price=float(search_raw.get("max_price", 1000)),
        max_total_price=float(search_raw.get("max_total_price", 1000)),
        districts=list(search_raw.get("districts") or []),
        max_available_from=search_raw.get("max_available_from"),
        min_area=(
            float(search_raw["min_area"])
            if search_raw.get("min_area") is not None
            else None
        ),
        furnished=str(search_raw.get("furnished", "preferred")),
        pages=int(search_raw.get("pages", 2)),
        delay_seconds=float(search_raw.get("delay_seconds", 1.5)),
        request_timeout=int(search_raw.get("request_timeout", 30)),
        enrich_bazos_detail=bool(search_raw.get("enrich_bazos_detail", True)),
        enrich_detail_gallery=bool(search_raw.get("enrich_detail_gallery", True)),
        verify_enabled=bool(search_raw.get("verify_enabled", True)),
        verify_concurrency=max(1, int(search_raw.get("verify_concurrency", 5))),
        verify_timeout=int(search_raw.get("verify_timeout", 15)),
    )
    notifications = raw.get("notifications", {}) or {}
    sources_raw = raw.get("sources", {}) or {}
    sources = {
        "nehnutelnosti": bool(sources_raw.get("nehnutelnosti", True)),
        "bazos": bool(sources_raw.get("bazos", True)),
        "bezrealitky": bool(sources_raw.get("bezrealitky", True)),
        "topreality": bool(sources_raw.get("topreality", True)),
        "reality": bool(sources_raw.get("reality", True)),
    }
    facebook_raw = raw.get("facebook", {}) or {}
    return AppConfig(
        search=search,
        sources=sources,
        facebook_groups=[str(g) for g in (facebook_raw.get("groups") or []) if g],
        discord_enabled=bool(notifications.get("discord_enabled", False)),
        discord_max_per_run=int(notifications.get("discord_max_per_run", 5)),
        scoring=dict(raw.get("scoring", {}) or {}),
    )
