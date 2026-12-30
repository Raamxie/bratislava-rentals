from app.config import AppConfig
from app.models import Listing
from app.pipeline import run_search
from app.scraper.base import ScraperError


def _make_config() -> AppConfig:
    config = AppConfig()
    config.search.verify_enabled = False
    # Fake scrapers have no detail pages to enrich from.
    config.search.enrich_detail_gallery = False
    config.search.delay_seconds = 0
    return config


class FixedScraper:
    """Returns the exact listings given (fresh copies per fetch)."""

    def __init__(self, listings, name="fixed"):
        self.name = name
        self._listings = listings

    def fetch(self, search):
        from copy import deepcopy

        return deepcopy(self._listings)


class FakeScraper:
    """Returns fresh Listing objects (score_all mutates them) on each fetch."""

    name = "fake"

    def __init__(self, specs):
        self._specs = specs

    def fetch(self, search):
        # Distinct titles/prices per spec, so dedupe (same price + similar
        # title) does not collapse them into one.
        return [
            Listing(id=id_, source=source,
                    title=f"Unique flat {source} {id_} reference {idx}q",
                    url=f"https://example.com/{source}/{id_}", price=700.0 + idx * 50)
            for idx, (source, id_) in enumerate(self._specs)
        ]


def _run(tmp_path, specs, monkeypatch):
    notified = []

    def fake_notify(listings, max_per_run=None, webhook_url=None):
        notified.extend(item.key for item in listings)
        return len(listings)

    monkeypatch.setattr("app.pipeline.notify_discord", fake_notify)
    result = run_search(
        config=_make_config(),
        listings_path=tmp_path / "listings.json",
        notify=True,
        scrapers=[FakeScraper(specs)],
    )
    return result, notified


def test_only_new_keys_notify_and_rerun_is_silent(tmp_path, monkeypatch):
    result, notified = _run(tmp_path, [("bazos", "1"), ("bazos", "2")], monkeypatch)
    assert result["new"] == 2
    assert result["notified"] == 2
    assert notified == ["bazos:1", "bazos:2"]

    result, notified = _run(tmp_path, [("bazos", "1"), ("bazos", "2")], monkeypatch)
    assert result["new"] == 0
    assert result["notified"] == 0
    assert notified == []


def test_same_bare_id_from_another_source_is_new(tmp_path, monkeypatch):
    _run(tmp_path, [("bazos", "1")], monkeypatch)
    result, notified = _run(tmp_path, [("bazos", "1"), ("reality", "1")], monkeypatch)
    assert result["new"] == 1
    assert notified == ["reality:1"]


def test_cross_post_arriving_in_later_run_is_not_new(tmp_path, monkeypatch):
    # First run stores the nehnutelnosti copy; the bazos copy (same flat,
    # truncated card title) only appears in the second run. It must be
    # recognised as a duplicate of the stored listing, not notified.
    neh = Listing(
        id="Ju7vaTtkKsX", source="nehnutelnosti",
        title="Okamžite voľný BYT na Krátkodobý nájom zatiaľ na 1 Mesiac "
              "Príde vám návšteve? Najlacnejšie riešenie",
        url="https://www.nehnutelnosti.sk/detail/Ju7vaTtkKsX/x", price=740.0, area=60.0,
    )
    baz = Listing(
        id="198944665", source="bazos",
        title="Okamžite voľný BYT na Krátkodobý nájom zatiaľ na 1 Mes",
        url="https://reality.bazos.sk/inzerat/198944665/x.php", price=740.0, area=60.0,
    )
    notified = []
    monkeypatch.setattr(
        "app.pipeline.notify_discord",
        lambda listings, max_per_run=None, webhook_url=None: notified.extend(
            item.key for item in listings
        ) or len(listings),
    )
    path = tmp_path / "listings.json"
    first = run_search(config=_make_config(), listings_path=path, notify=True,
                       scrapers=[FixedScraper([neh], name="nehnutelnosti")])
    assert first["new"] == 1 and notified == ["nehnutelnosti:Ju7vaTtkKsX"]
    notified.clear()
    second = run_search(config=_make_config(), listings_path=path, notify=True,
                        scrapers=[FixedScraper([baz], name="bazos")])
    assert second["new"] == 0
    assert second["notified"] == 0
    assert second["total_stored"] == 1
    assert notified == []


def test_gallery_enrichment_only_for_new_unitedclassifieds_listings(tmp_path, monkeypatch):
    config = _make_config()
    config.search.enrich_detail_gallery = True

    def fake_fetch_gallery(listing, search):
        return Listing(
            **{**listing.__dict__, "image_urls": ["https://example.com/big.jpg"],
               "image_url": "https://example.com/big.jpg"}
        )

    calls = []

    def recording_fetch_gallery(listing, search):
        calls.append(listing.key)
        return fake_fetch_gallery(listing, search)

    monkeypatch.setattr("app.pipeline.fetch_gallery", recording_fetch_gallery)
    monkeypatch.setattr("app.pipeline.notify_discord", lambda *a, **k: 0)
    path = tmp_path / "listings.json"
    make = lambda source, id_: Listing(  # noqa: E731
        id=id_, source=source, title=f"Flat {source} {id_} long unique title here",
        url=f"https://example.com/{source}/{id_}", price=700.0, area=50.0,
    )
    run_search(config=config, listings_path=path, notify=False,
               scrapers=[FixedScraper([make("nehnutelnosti", "A"), make("bazos", "B")])])
    assert calls == ["nehnutelnosti:A"]  # bazos enriches via its own detail fetch
    # Second run: A is already stored, so no gallery fetch for it.
    run_search(config=config, listings_path=path, notify=False,
               scrapers=[FixedScraper([make("nehnutelnosti", "A"), make("reality", "C")])])
    assert calls == ["nehnutelnosti:A", "reality:C"]


class BrokenScraper:
    """Raises ScraperError, as when a source's page structure changed."""

    name = "broken"

    def fetch(self, search):
        raise ScraperError("No SearchResultsPage JSON-LD found in broken.sk page")


def test_failing_scraper_alerts_and_other_sources_still_run(tmp_path, monkeypatch):
    alerts = []
    monkeypatch.setattr("app.pipeline.notify_discord", lambda *a, **k: 0)
    monkeypatch.setattr(
        "app.pipeline.notify_scraper_errors",
        lambda errors: alerts.append(list(errors)) or True,
    )
    result = run_search(
        config=_make_config(),
        listings_path=tmp_path / "listings.json",
        notify=True,
        scrapers=[BrokenScraper(), FakeScraper([("bazos", "1")])],
    )
    assert result["errors"] == [
        "broken: No SearchResultsPage JSON-LD found in broken.sk page"
    ]
    assert result["fetched"] == 1  # healthy source still processed
    assert alerts == [result["errors"]]


def test_scraper_error_alert_fires_even_when_listing_notify_disabled(tmp_path, monkeypatch):
    alerts = []
    monkeypatch.setattr("app.pipeline.notify_discord", lambda *a, **k: 0)
    monkeypatch.setattr(
        "app.pipeline.notify_scraper_errors",
        lambda errors: alerts.append(list(errors)) or True,
    )
    run_search(
        config=_make_config(),
        listings_path=tmp_path / "listings.json",
        notify=False,
        scrapers=[BrokenScraper()],
    )
    assert len(alerts) == 1
