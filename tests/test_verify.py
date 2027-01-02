from app.models import Listing
from app.scraper.bazos import normalize_detail_url
from app.verify import _is_detail_url, _redirected_to_other_page, looks_dead, verify_listings


def make(source: str, id_: str, url: str) -> Listing:
    return Listing(id=id_, source=source, title=f"Byt {id_}", url=url)


def test_normalize_detail_url_fixes_www_host():
    assert (
        normalize_detail_url("https://www.bazos.sk/inzerat/198864392/x.php")
        == "https://reality.bazos.sk/inzerat/198864392/x.php"
    )
    assert (
        normalize_detail_url("https://reality.bazos.sk/inzerat/1/x.php")
        == "https://reality.bazos.sk/inzerat/1/x.php"
    )
    assert (
        normalize_detail_url("https://www.nehnutelnosti.sk/detail/abc/x")
        == "https://www.nehnutelnosti.sk/detail/abc/x"
    )


def test_looks_dead_by_status():
    assert looks_dead(404, "<html>whatever</html>")
    assert looks_dead(410, "")
    assert not looks_dead(500, "")
    assert not looks_dead(200, "<html><title>Real listing</title>")


def test_looks_dead_by_bazos_404_body():
    body = "<title>404 stránka nenájdená</title><h1>404 stránka nenájdená</h1>"
    assert looks_dead(200, body)


def test_verify_listings_drops_dead_keeps_unknown_and_alive(monkeypatch):
    fake = {
        "https://reality.bazos.sk/inzerat/1/x.php": "alive",
        "https://reality.bazos.sk/inzerat/2/x.php": "dead",
        "https://www.nehnutelnosti.sk/detail/abc/x": "unknown",
    }
    monkeypatch.setattr("app.verify.verify_url", lambda url, timeout=15.0: fake[url])

    listings = [
        make("bazos", "1", "https://reality.bazos.sk/inzerat/1/x.php"),
        make("bazos", "2", "https://reality.bazos.sk/inzerat/2/x.php"),
        make("nehnutelnosti", "abc", "https://www.nehnutelnosti.sk/detail/abc/x"),
        make("facebook_group", "fb1", "(pasted from Facebook — no URL)"),
    ]
    kept, checked, dead, unknown = verify_listings(listings, timeout=1, concurrency=2)

    assert [item.id for item in kept] == ["1", "abc", "fb1"]
    assert (checked, dead, unknown) == (3, 1, 1)
    assert kept[0].verified is True and kept[0].verified_at
    assert kept[1].verified is None  # transient failure: kept, unchecked
    assert kept[2].verified is None  # Facebook imports are never checked


def test_redirected_to_other_page_catches_reality_index_fallback():
    detail = (
        "https://www.reality.sk/byty/prenajom-2-izbovy-byt/JuyE22syhX3/"
    )
    # Bogus reality.sk IDs return 200 but redirect to the /byty/ index.
    assert _redirected_to_other_page(detail, "https://www.reality.sk/byty/")
    assert not _redirected_to_other_page(detail, detail)
    assert not _redirected_to_other_page(detail, detail.rstrip("/"))
    assert not _redirected_to_other_page(
        "http://www.reality.sk/byty/x/AbC/", "https://www.reality.sk/byty/x/AbC/"
    )


def test_redirect_between_topreality_detail_generations_is_not_dead():
    # Legacy URL 302s to its Next.js twin (and the reverse): same ad,
    # same host, still a detail page — not a removed listing.
    legacy = (
        "https://www.topreality.sk/prenajom-priestranny-2-izbovy-byt-"
        "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova-r9445519.html"
    )
    new = (
        "https://www.topreality.sk/detail/prenajom-priestranny-2-izbovy-byt-"
        "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova/JuSIy8A0MBJ/"
    )
    assert not _redirected_to_other_page(legacy, new)
    assert not _redirected_to_other_page(new, legacy)
    # ... but a redirect to a category/index page still means dead.
    assert _redirected_to_other_page(legacy, "https://www.topreality.sk/bratislava/byty/2-izbovy-byt/prenajom/")
    assert _redirected_to_other_page(legacy, "https://www.topreality.sk/")


def test_redirect_to_detail_on_other_host_is_dead():
    # A detail-shaped URL on a different host is not the same ad.
    legacy = (
        "https://www.topreality.sk/prenajom-priestranny-2-izbovy-byt-"
        "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova-r9445519.html"
    )
    assert _redirected_to_other_page(
        legacy,
        "https://example.com/detail/prenajom-priestranny-2-izbovy-byt-"
        "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova/JuSIy8A0MBJ/",
    )


def test_redirect_between_generations_ignores_query_and_trailing_slash():
    # The legacy URL sometimes 302s to its Next.js twin with a
    # ``?_v=1`` cache-buster; query strings are not a different page.
    legacy = (
        "https://www.topreality.sk/prenajom-priestranny-2-izbovy-byt-"
        "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova-r9445519.html"
    )
    new = (
        "https://www.topreality.sk/detail/prenajom-priestranny-2-izbovy-byt-"
        "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova/JuSIy8A0MBJ"
    )
    assert not _redirected_to_other_page(legacy, new + "/?_v=1")
    assert not _redirected_to_other_page(legacy, new)


def test_is_detail_url_classification():
    assert _is_detail_url(
        "https://www.topreality.sk/some-flat-r1234567.html")
    assert _is_detail_url(
        "https://www.topreality.sk/some-flat-r1234567.html?_v=1")
    assert _is_detail_url("https://www.topreality.sk/detail/some-flat/AbC123/")
    assert _is_detail_url("https://www.topreality.sk/detail/some-flat/AbC123")
    assert not _is_detail_url("https://www.topreality.sk/")
    assert not _is_detail_url(
        "https://www.topreality.sk/bratislava/byty/2-izbovy-byt/prenajom/")
    assert not _is_detail_url("https://www.topreality.sk/detail/")
    assert not _is_detail_url("https://www.reality.sk/byty/")


def test_verify_listings_empty():
    assert verify_listings([], timeout=1) == ([], 0, 0, 0)
