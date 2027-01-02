"""Core data model shared by scrapers, filters, scoring, and storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Listing:
    id: str  # stable source-specific id, e.g. nehnutelnosti "JutEHSs2BhO"
    source: str  # e.g. "nehnutelnosti"
    title: str
    url: str
    price: float | None = None  # base monthly rent, EUR
    total_price: float | None = None  # rent + utilities, when stated
    services: float | None = None  # utilities part, when stated
    area: float | None = None  # m^2
    rooms: int | None = None  # total rooms, when known
    layout_raw: str | None = None  # e.g. "2+1", "2+kk"
    layout_class: str = "unknown"  # primary | fallback | excluded | unknown
    district: str | None = None
    city: str | None = None  # structured location, when the source provides one
    furnished: bool | None = None  # True / False / None = unknown
    available_from: str | None = None  # ISO date, or None
    available_immediately: bool = False
    availability_unknown: bool = True
    image_url: str | None = None  # primary photo (kept for older consumers)
    image_urls: list[str] = field(default_factory=list)  # full gallery, first == image_url
    category: str | None = None
    description: str = ""
    balcony: bool = False
    elevator: bool = False
    parking: bool = False
    posted_at: str | None = None  # ISO datetime from the source, when known
    verified: bool | None = None  # True = detail page checked live, False = dead link, None = unchecked
    verified_at: str | None = None  # ISO datetime of the last live check
    # Filled in by scoring / storage:
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    first_seen: str | None = None
    last_seen: str | None = None
    is_new: bool = False
    notified_at: str | None = None  # ISO datetime the Discord notification went out; None = still pending

    @property
    def key(self) -> str:
        """Deduplication key for this source."""

        return f"{self.source}:{self.id}"

    def all_image_urls(self) -> list[str]:
        """Deduplicated photo URLs, primary first (``image_url`` then gallery)."""

        result: list[str] = []
        for url in (self.image_url, *(self.image_urls or [])):
            if url and url not in result:
                result.append(url)
        return result

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Listing":
        fields = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in fields})
