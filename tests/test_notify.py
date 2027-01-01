import json

import httpx

from app import notify
from app.models import Listing


def _listing(id_: str, title: str | None = None) -> Listing:
    return Listing(
        id=id_,
        source="bazos",
        title=title or f"Byt {id_}",
        url=f"https://reality.bazos.sk/inzerat/{id_}/x.php",
        price=800.0,
        total_price=900.0,
        district="Staré Mesto",
        layout_raw="2+1",
        area=55.0,
        available_immediately=True,
        image_url="https://example.com/photo.jpg",
        description="Call 0900 123 456 for details.",
        score=42,
        reasons=["€800/mo rent", "layout 2+1"],
    )


# Capture the real class before _patch_client monkeypatches httpx.Client.
_RealClient = httpx.Client


class _FakeClient:
    """Context-manager stand-in for httpx.Client backed by MockTransport."""

    def __init__(self, transport, *args, **kwargs):
        self._client = _RealClient(transport=transport)

    def __enter__(self):
        return self._client

    def __exit__(self, *exc):
        self._client.close()
        return False


def _patch_client(monkeypatch, handler, requests):
    def factory(*args, **kwargs):
        def record(request):
            requests.append(request)
            return handler(request)

        return _FakeClient(httpx.MockTransport(record))

    monkeypatch.setattr(notify.httpx, "Client", factory)
    # Don't actually wait out retry backoffs.
    monkeypatch.setattr(notify.time, "sleep", lambda *_args: None)


def _ok(request):
    return httpx.Response(204)


def test_no_webhook_url_sends_nothing(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    assert notify.notify_discord([_listing("1")]) == 0
    assert requests == []


def test_empty_listings_sends_nothing(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    assert notify.notify_discord([], webhook_url="https://discord.example/webhook") == 0
    assert requests == []


def test_one_message_per_offer_and_unlimited_when_max_is_zero(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    sent = notify.notify_discord(
        [_listing(str(i)) for i in range(23)],
        max_per_run=0,
        webhook_url="https://discord.example/webhook",
    )
    assert sent == 23
    # 23 offer messages + one trailing @everyone ping.
    assert len(requests) == 24
    # Each offer message carries only its own embed(s), sent silently.
    assert [len(json.loads(r.content)["embeds"]) for r in requests[:23]] == [1] * 23
    assert [json.loads(r.content)["embeds"][0]["title"] for r in requests[:23]] == [
        f"Byt {i}" for i in range(23)
    ]
    assert all(json.loads(r.content).get("flags") == 4096 for r in requests[:23])
    assert json.loads(requests[-1].content)["content"].startswith("@everyone")


def test_max_per_run_caps_listings(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    sent = notify.notify_discord(
        [_listing(str(i)) for i in range(5)],
        max_per_run=2,
        webhook_url="https://discord.example/webhook",
    )
    assert sent == 2
    # 2 offer messages + one trailing ping.
    assert len(requests) == 3
    assert [len(json.loads(r.content)["embeds"]) for r in requests[:2]] == [1, 1]
    assert json.loads(requests[2].content)["content"].startswith("@everyone")


def test_embed_fields_and_no_description_leak(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    assert notify.notify_discord([_listing("7")], webhook_url="https://discord.example/webhook") == 1
    embed = json.loads(requests[0].content)["embeds"][0]
    assert embed["title"] == "Byt 7"
    assert embed["url"].endswith("/7/x.php")
    assert embed["image"] == {"url": "https://example.com/photo.jpg"}
    assert embed["footer"]["text"] == "Score 42 • bazos"
    field_names = {field["name"] for field in embed["fields"]}
    assert {"Price", "All-in", "District", "Layout", "Area", "Available"} <= field_names
    assert "0900 123 456" not in requests[0].content.decode()


def test_gallery_posts_up_to_three_photos(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    listing = _listing("9")
    listing.image_urls = [
        "https://example.com/photo.jpg",  # duplicate of image_url
        "https://example.com/photo2.jpg",
        "https://example.com/photo3.jpg",
        "https://example.com/photo4.jpg",  # over the cap
    ]
    # One message for the offer, carrying up to 3 photo embeds.
    assert notify.notify_discord([listing], webhook_url="https://discord.example/webhook") == 1
    assert len(requests) == 2  # offer message + trailing ping
    embeds = json.loads(requests[0].content)["embeds"]
    assert embeds[0]["image"] == {"url": "https://example.com/photo.jpg"}
    assert embeds[0]["fields"]  # main embed keeps the structured fields
    assert embeds[1]["image"] == {"url": "https://example.com/photo2.jpg"}
    assert embeds[2]["image"] == {"url": "https://example.com/photo3.jpg"}
    assert "photo4.jpg" not in requests[0].content.decode()


def test_galleries_stay_within_their_own_offer_message(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    first = _listing("21")
    first.image_url = "https://example.com/first.jpg"
    first.image_urls = ["https://example.com/first.jpg", "https://example.com/first2.jpg"]
    second = _listing("22")
    assert notify.notify_discord(
        [first, second], webhook_url="https://discord.example/webhook"
    ) == 2
    assert len(requests) == 3  # two offer messages + trailing ping
    first_embeds = json.loads(requests[0].content)["embeds"]
    second_embeds = json.loads(requests[1].content)["embeds"]
    assert [e["title"] for e in first_embeds] == ["Byt 21", "Byt 21"]
    assert [e["image"]["url"] for e in first_embeds] == [
        "https://example.com/first.jpg", "https://example.com/first2.jpg",
    ]
    assert [e["title"] for e in second_embeds] == ["Byt 22"]


def test_gallery_only_image_urls_without_primary(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    listing = _listing("10")
    listing.image_url = None
    listing.image_urls = ["https://example.com/a.jpg", "https://example.com/b.jpg"]
    assert notify.notify_discord([listing], webhook_url="https://discord.example/webhook") == 1
    assert len(requests) == 2  # offer message + trailing ping
    embeds = json.loads(requests[0].content)["embeds"]
    assert embeds[0]["image"] == {"url": "https://example.com/a.jpg"}
    assert embeds[1]["image"] == {"url": "https://example.com/b.jpg"}


def test_retries_429_then_succeeds(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(204)

    requests = []
    _patch_client(monkeypatch, handler, requests)
    assert notify.notify_discord([_listing("1")], webhook_url="https://discord.example/webhook") == 1
    # Offer: 429 then retry success; then the ping.
    assert calls["n"] == 3


def test_large_retry_after_is_capped(monkeypatch):
    # A huge Retry-After must not stall the pipeline for minutes:
    # waits are capped and the send keeps retrying instead.
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(429, headers={"Retry-After": "1800"})
        return httpx.Response(204)

    requests, sleeps = [], []
    _patch_client(monkeypatch, handler, requests)
    monkeypatch.setattr(notify.time, "sleep", sleeps.append)
    assert notify.notify_discord([_listing("1")], webhook_url="https://discord.example/webhook") == 1
    assert calls["n"] == 4  # offer: two capped waits, then success; plus the ping
    assert sleeps == [notify._MAX_RETRY_DELAY, notify._MAX_RETRY_DELAY]


def test_failed_message_does_not_stop_later_messages(monkeypatch):
    def handler(request):
        embeds = json.loads(request.content).get("embeds", [])
        if embeds and embeds[0]["title"] == "Byt 0":
            return httpx.Response(500)
        return httpx.Response(204)

    requests = []
    _patch_client(monkeypatch, handler, requests)
    listings = [_listing(str(i)) for i in range(12)]
    sent = notify.notify_discord(listings, webhook_url="https://discord.example/webhook")
    # First message exhausts retries; the other 11 succeed, then the ping.
    assert sent == 11
    assert len(requests) == 5 + 11 + 1
    assert json.loads(requests[-1].content)["content"] == (
        "@everyone — 11 new offers posted above (11 × bazos). "
        "Reply to an offer to claim it."
    )


def test_offers_silent_and_final_ping_is_loud(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    first = _listing("31")
    second = _listing("32")
    second.source = "nehnutelnosti"
    assert notify.notify_discord(
        [first, second], webhook_url="https://discord.example/webhook"
    ) == 2
    assert len(requests) == 3  # two silent offers, then one ping
    for request in requests[:2]:
        payload = json.loads(request.content)
        assert payload["flags"] == 4096  # SUPPRESS_NOTIFICATIONS
        assert payload["allowed_mentions"] == {"parse": []}
    ping = json.loads(requests[2].content)
    assert "flags" not in ping
    assert ping["allowed_mentions"] == {"parse": ["everyone"]}
    assert ping["content"] == (
        "@everyone — 2 new offers posted above "
        "(1 × bazos, 1 × nehnutelnosti). Reply to an offer to claim it."
    )
    assert "embeds" not in ping


def test_single_offer_ping_uses_singular(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    assert notify.notify_discord([_listing("41")], webhook_url="https://discord.example/webhook") == 1
    assert json.loads(requests[-1].content)["content"] == (
        "@everyone — 1 new offer posted above (1 × bazos). "
        "Reply to an offer to claim it."
    )


def test_no_ping_when_all_offers_fail(monkeypatch):
    requests = []
    _patch_client(monkeypatch, lambda request: httpx.Response(500), requests)
    assert notify.notify_discord(
        [_listing("51"), _listing("52")], webhook_url="https://discord.example/webhook"
    ) == 0
    # Both offers exhaust retries; no ping is sent.
    assert len(requests) == 10
    assert all("@everyone" not in r.content.decode() for r in requests)


def test_client_error_not_retried(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(404)

    requests = []
    _patch_client(monkeypatch, handler, requests)
    assert notify.notify_discord([_listing("1")], webhook_url="https://discord.example/webhook") == 0
    assert calls["n"] == 1


def test_network_error_retries_then_gives_up(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    requests = []
    _patch_client(monkeypatch, handler, requests)
    assert notify.notify_discord([_listing("1")], webhook_url="https://discord.example/webhook") == 0
    assert len(requests) == 5


def test_config_loads_zero_max_as_unlimited():
    from app.config import load_config

    cfg = load_config()
    assert cfg.discord_enabled is True
    assert cfg.discord_max_per_run == 0


def test_scraper_error_alert_suggests_upstream_structure_change(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    errors = [
        "nehnutelnosti: No SearchResultsPage JSON-LD found in nehnutelnosti.sk page",
        "bazos: Failed to fetch https://reality.bazos.sk/: ConnectError",
    ]
    assert notify.notify_scraper_errors(errors, webhook_url="https://discord.example/webhook") is True
    assert len(requests) == 1
    embed = json.loads(requests[0].content)["embeds"][0]
    assert "Scraper failure" in embed["title"]
    assert all(error in embed["description"] for error in errors)
    assert "results-page structure may have changed upstream" in embed["description"]


def test_scraper_error_alert_for_fetch_only_errors(monkeypatch):
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    assert notify.notify_scraper_errors(
        ["reality: Failed to fetch https://www.reality.sk/: TimeoutException"],
        webhook_url="https://discord.example/webhook",
    ) is True
    embed = json.loads(requests[0].content)["embeds"][0]
    assert "unreachable after retries" in embed["description"]
    assert "results-page structure" not in embed["description"]


def test_scraper_error_alert_no_webhook_or_no_errors(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    requests = []
    _patch_client(monkeypatch, _ok, requests)
    assert notify.notify_scraper_errors(["bazos: boom"]) is False
    assert notify.notify_scraper_errors([], webhook_url="https://discord.example/webhook") is False
    assert requests == []


def test_scraper_error_alert_retries_transient_failure(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(500) if calls["n"] == 1 else httpx.Response(204)

    requests = []
    _patch_client(monkeypatch, handler, requests)
    assert notify.notify_scraper_errors(
        ["bazos: boom"], webhook_url="https://discord.example/webhook"
    ) is True
    assert calls["n"] == 2
