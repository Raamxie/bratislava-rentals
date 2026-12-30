from app.config import AppConfig
from app.models import Listing
from app.pipeline import run_search


def _make_config() -> AppConfig:
    config = AppConfig()
    config.search.verify_enabled = False
    return config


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
