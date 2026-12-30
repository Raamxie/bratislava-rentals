import httpx
import pytest

from app import forum_proxy
from app.forum_proxy import check_updates, post_favourite
from app.models import Listing


def _fake_post(payload, status=200):
    def fake_post(url, **kwargs):
        fake_post.calls.append((url, kwargs))
        return httpx.Response(status, json=payload, request=httpx.Request("POST", url))

    fake_post.calls = []
    return fake_post


def test_post_favourite_sends_source_and_id(monkeypatch):
    fake = _fake_post({"ok": True, "thread_url": "https://discord.com/channels/1/2"})
    monkeypatch.setattr(httpx, "post", fake)
    result = post_favourite("bazos", "42", proxy_url="https://worker.example/")
    assert result["thread_url"] == "https://discord.com/channels/1/2"
    url, kwargs = fake.calls[0]
    assert url == "https://worker.example/favourite"
    assert kwargs["json"] == {"source": "bazos", "id": "42"}


def test_post_favourite_no_proxy_configured(monkeypatch):
    monkeypatch.delenv("FORUM_PROXY_URL", raising=False)
    assert post_favourite("bazos", "42") is None


def test_post_favourite_http_error_returns_none(monkeypatch):
    monkeypatch.setattr(httpx, "post", _fake_post({}, status=502))
    assert post_favourite("bazos", "42", proxy_url="https://worker.example") is None


def test_check_updates_sends_secret(monkeypatch):
    fake = _fake_post({"ok": True, "checked": 3, "updated": 1, "dead": 0, "skipped_cooldown": 0})
    monkeypatch.setattr(httpx, "post", fake)
    result = check_updates(proxy_url="https://worker.example", secret="s3cret")
    assert result["updated"] == 1
    url, kwargs = fake.calls[0]
    assert url == "https://worker.example/internal/check-updates"
    assert kwargs["headers"]["X-Proxy-Secret"] == "s3cret"


def test_check_updates_requires_secret(monkeypatch):
    monkeypatch.delenv("FORUM_PROXY_SECRET", raising=False)
    assert check_updates(proxy_url="https://worker.example") is None


def test_toggle_save_posts_only_on_save_transition(tmp_path, monkeypatch):
    import app.main as main

    listing = Listing(id="42", source="bazos", title="Flat", url="https://example.com/42")
    state_path = tmp_path / "user_state.json"
    monkeypatch.setattr(main, "DEFAULT_STATE_PATH", state_path)
    monkeypatch.setattr(main, "get_listings", lambda: [listing])
    calls = []
    monkeypatch.setattr(
        main, "post_favourite",
        lambda source, lid: calls.append((source, lid)) or {"ok": True, "thread_url": "https://discord.com/channels/1/2"},
    )
    response = main.toggle_save("42")  # save -> posts
    assert response.status_code == 303
    assert calls == [("bazos", "42")]
    assert "discord.com/channels/1/2" in response.headers["location"]
    response = main.toggle_save("42")  # unsave -> no post
    assert response.status_code == 303
    assert calls == [("bazos", "42")]
    assert response.headers["location"] == "/"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
