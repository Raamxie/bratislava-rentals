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


FIALOVA_SLUG = ("prenajom-priestranny-2-izbovy-byt-s-balkonom-"
                "klimatizaciou-a-garazovym-statim-slnecnice-fialova")
FIALOVA_TITLE = ("PRENÁJOM | Priestranný 2-izbový byt s balkónom, "
                 "klimatizáciou a garážovým státím– Slnečnice, Fialová")
FIALOVA_LEGACY_URL = (f"https://www.topreality.sk/{FIALOVA_SLUG}-r9445519.html")
FIALOVA_DETAIL_URL = (f"https://www.topreality.sk/detail/{FIALOVA_SLUG}/JuSIy8A0MBJ/")


def _fialova(id_, url, first_seen, price=800.0):
    listing = Listing(id=id_, source="topreality", title=FIALOVA_TITLE, url=url,
                      price=price, area=59.0)
    listing.first_seen = first_seen
    return listing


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


def test_default_run_stores_without_notifying(tmp_path, monkeypatch):
    # Production entry points use the default (no immediate notify):
    # the store gains the listing, the summary reports new_keys, and
    # notification happens later via notify_pending after the push.
    def boom(*args, **kwargs):
        raise AssertionError("run_search must not notify by default")

    monkeypatch.setattr("app.pipeline.notify_discord", boom)
    result = run_search(
        config=_make_config(),
        listings_path=tmp_path / "listings.json",
        scrapers=[FakeScraper([("bazos", "1")])],
    )
    assert result["new"] == 1 and result["new_keys"] == ["bazos:1"]
    assert result["notified"] == 0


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


def test_stored_duplicates_are_pruned_on_next_run(tmp_path, monkeypatch):
    # Two copies of the same flat were stored before the cross-run
    # guard existed; a later run must self-heal the store even when
    # neither copy is re-fetched, without notifying.
    from app.store import save_listings

    neh = Listing(id="JulrF6hBMFJ", source="nehnutelnosti",
                  title="Prenájom kompletne zariadeného 2-izbového bytu – Bratislava, Karlova Ves",
                  url="https://example.com/neh", price=680.0, area=38.0)
    reality = Listing(id="JulrF6hBMFJ", source="reality",
                      title="Prenájom kompletne zariadeného 2-izbového bytu – Bratislava, Karlova Ves",
                      url="https://example.com/reality", price=680.0, area=38.0)
    neh.first_seen = neh.last_seen = "2026-12-29T04:53:39+00:00"
    reality.first_seen = reality.last_seen = "2026-12-30T11:41:51+00:00"
    path = tmp_path / "listings.json"
    save_listings(path, {"updated_at": None, "listings": [neh.to_dict(), reality.to_dict()]})

    monkeypatch.setattr("app.pipeline.notify_discord", lambda *a, **k: 0)
    result = run_search(config=_make_config(), listings_path=path, notify=True, scrapers=[])
    assert result["total_stored"] == 1
    assert result["notified"] == 0
    from app.store import load_listings

    assert [item["source"] for item in load_listings(path)["listings"]] == ["nehnutelnosti"]


def test_stored_topreality_numeric_id_migrates_to_slug_without_renotifying(tmp_path, monkeypatch):
    # Stored before the slug-id change (numeric id, legacy URL); the
    # next fetch serves the same ad. It must refresh under the slug
    # key, preserving first_seen, not notify as new.
    from app.store import load_listings, save_listings

    config = _make_config()
    slug = "prenajom-priestranny-2-izbovy-byt-slnecnice-fialova"
    stored = Listing(
        id="9445519", source="topreality",
        title="PRENÁJOM | Priestranný 2-izbový byt s balkónom, klimatizáciou a garážovým státím– Slnečnice, Fialová",
        url=f"https://www.topreality.sk/prenajom-priestranny-2-izbovy-byt-slnecnice-fialova-r9445519.html",
        price=800.0, area=59.0,
    )
    stored.first_seen = "2027-01-02T04:52:35+00:00"
    path = tmp_path / "listings.json"
    save_listings(path, {"updated_at": None, "listings": [stored.to_dict()]})

    notified = []
    monkeypatch.setattr(
        "app.pipeline.notify_discord",
        lambda listings, max_per_run=None, webhook_url=None: notified.extend(
            item.key for item in listings
        ) or len(listings),
    )
    fresh = Listing(
        id=slug, source="topreality", title=stored.title, url=stored.url,
        price=800.0, area=59.0,
    )
    result = run_search(config=config, listings_path=path, notify=True,
                        scrapers=[FixedScraper([fresh], name="topreality")])
    assert result["new"] == 0 and result["notified"] == 0 and notified == []
    assert result["total_stored"] == 1
    payload = load_listings(path)
    assert payload["listings"][0]["id"] == slug
    assert payload["listings"][0]["first_seen"] == "2027-01-02T04:52:35+00:00"


def test_both_numeric_and_slug_copies_collapse_without_renotifying(tmp_path, monkeypatch):
    # The 2027-01-02T08:45Z store held the same flat twice (numeric
    # id from a pre-fix run, slug id from a post-fix run). A slug
    # fetch must refresh the earliest copy, not add a third.
    from app.store import load_listings, save_listings

    path = tmp_path / "listings.json"
    save_listings(path, {"updated_at": None, "listings": [
        _fialova(FIALOVA_SLUG, FIALOVA_LEGACY_URL, "2027-01-02T08:45:40+00:00").to_dict(),
        _fialova("9445519", FIALOVA_LEGACY_URL, "2027-01-02T08:41:36+00:00").to_dict(),
    ]})
    notified = []
    monkeypatch.setattr(
        "app.pipeline.notify_discord",
        lambda listings, max_per_run=None, webhook_url=None: notified.extend(
            item.key for item in listings
        ) or len(listings),
    )
    result = run_search(
        config=_make_config(), listings_path=path, notify=True,
        scrapers=[FixedScraper([_fialova(FIALOVA_SLUG, FIALOVA_LEGACY_URL, None)], name="topreality")],
    )
    assert result["new"] == 0 and result["notified"] == 0 and notified == []
    payload = load_listings(path)
    hits = [x for x in payload["listings"] if x.get("source") == "topreality"]
    assert len(hits) == 1
    assert hits[0]["id"] == FIALOVA_SLUG
    assert hits[0]["first_seen"] == "2027-01-02T08:41:36+00:00"


def test_stored_nextjs_token_id_migrates_to_slug_without_renotifying(tmp_path, monkeypatch):
    # Stored by the Next.js generation (token id, /detail/ URL); the
    # next fetch serves the legacy URL. Migration keys on the slug
    # from either URL form.
    from app.store import load_listings, save_listings

    path = tmp_path / "listings.json"
    save_listings(path, {"updated_at": None, "listings": [
        _fialova("JuSIy8A0MBJ", FIALOVA_DETAIL_URL, "2027-01-02T06:00:00+00:00").to_dict(),
    ]})
    notified = []
    monkeypatch.setattr(
        "app.pipeline.notify_discord",
        lambda listings, max_per_run=None, webhook_url=None: notified.extend(
            item.key for item in listings
        ) or len(listings),
    )
    result = run_search(
        config=_make_config(), listings_path=path, notify=True,
        scrapers=[FixedScraper([_fialova(FIALOVA_SLUG, FIALOVA_LEGACY_URL, None)], name="topreality")],
    )
    assert result["new"] == 0 and result["notified"] == 0 and notified == []
    payload = load_listings(path)
    assert payload["listings"][0]["id"] == FIALOVA_SLUG
    assert payload["listings"][0]["first_seen"] == "2027-01-02T06:00:00+00:00"


def test_price_basis_change_on_same_ad_does_not_renotify(tmp_path, monkeypatch):
    # Legacy cards show base + services; the Next.js format shows the
    # all-in price. Same slug key, different price: a refresh, not new.
    from app.store import save_listings

    path = tmp_path / "listings.json"
    save_listings(path, {"updated_at": None, "listings": [
        _fialova(FIALOVA_SLUG, FIALOVA_LEGACY_URL, "2027-01-02T08:41:36+00:00", price=800.0).to_dict(),
    ]})
    notified = []
    monkeypatch.setattr(
        "app.pipeline.notify_discord",
        lambda listings, max_per_run=None, webhook_url=None: notified.extend(
            item.key for item in listings
        ) or len(listings),
    )
    result = run_search(
        config=_make_config(), listings_path=path, notify=True,
        scrapers=[FixedScraper([_fialova(FIALOVA_SLUG, FIALOVA_DETAIL_URL, None, price=990.0)], name="topreality")],
    )
    assert result["new"] == 0 and result["notified"] == 0 and notified == []


def test_dead_verdict_within_grace_does_not_prune_or_renotify(tmp_path, monkeypatch):
    # topreality.sk flaps between detail-page generations, so verify
    # intermittently calls a live ad dead. A stored listing verified
    # alive moments ago must survive one dead verdict; only a dead
    # verdict after the grace window prunes it.
    from datetime import datetime, timedelta, timezone

    from app.store import load_listings, save_listings

    config = _make_config()
    config.search.verify_enabled = True
    listing = Listing(
        id="prenajom-priestranny-2-izbovy-byt-slnecnice-fialova",
        source="topreality",
        title="PRENÁJOM | Priestranný 2-izbový byt s balkónom, klimatizáciou a garážovým státím– Slnečnice, Fialová",
        url="https://www.topreality.sk/prenajom-priestranny-2-izbovy-byt-slnecnice-fialova-r9445519.html",
        price=800.0, area=59.0,
    )
    notified = []
    monkeypatch.setattr(
        "app.pipeline.notify_discord",
        lambda listings, max_per_run=None, webhook_url=None: notified.extend(
            item.key for item in listings
        ) or len(listings),
    )

    def alive_verify(items, timeout=15.0, concurrency=5):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for item in items:
            item.verified = True
            item.verified_at = now
        return list(items), len(items), 0, 0

    def dead_verify(items, timeout=15.0, concurrency=5):
        return [], len(items), len(items), 0

    path = tmp_path / "listings.json"
    monkeypatch.setattr("app.pipeline.verify_listings", alive_verify)
    first = run_search(config=config, listings_path=path, notify=True,
                       scrapers=[FixedScraper([listing], name="topreality")])
    assert first["new"] == 1 and first["total_stored"] == 1
    notified.clear()

    # Flaky dead verdict right after an alive one: kept, no renotify.
    monkeypatch.setattr("app.pipeline.verify_listings", dead_verify)
    second = run_search(config=config, listings_path=path, notify=True,
                        scrapers=[FixedScraper([listing], name="topreality")])
    assert second["total_stored"] == 1
    assert second["notified"] == 0 and notified == []

    # Grace expired (last alive verification 2h ago): dead prunes it.
    payload = load_listings(path)
    payload["listings"][0]["verified_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=2)
    ).isoformat(timespec="seconds")
    save_listings(path, payload)
    third = run_search(config=config, listings_path=path, notify=True,
                       scrapers=[FixedScraper([listing], name="topreality")])
    assert third["total_stored"] == 0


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
