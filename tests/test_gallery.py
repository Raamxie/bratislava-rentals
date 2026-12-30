from app.config import SearchConfig
from app.models import Listing
from app.scraper import gallery
from app.scraper.base import ScraperError


def _listing():
    return Listing(
        id="Ju3RZQqAFyQ",
        source="reality",
        title="Moderný 2 izbový apartmán",
        url="https://www.reality.sk/byty/x/Ju3RZQqAFyQ/",
        price=800.0,
        image_url="https://img.unitedclassifieds.sk/foto/268x206/M5mfgocuyf_fss?st=old",
        image_urls=["https://img.unitedclassifieds.sk/foto/268x206/M5mfgocuyf_fss?st=old"],
    )


# Reality detail shape: Product.image is a list of plain URL strings.
REALITY_DETAIL = """
<html><head>
<script type="application/ld+json">
{"@graph": [{"@type": "Product", "image": [
  "https://s.unitedclassifieds.sk/jul/M5mfgocuyf_fss?st=AAA&amp;ts=1&amp;e=0",
  "https://s.unitedclassifieds.sk/jul/MBmLNssgiZ_fss?st=BBB&amp;ts=1&amp;e=0",
  "https://s.unitedclassifieds.sk/jul/M5mfgocuyf_fss?st=AAA&amp;ts=1&amp;e=0"
]}]}
</script></head><body></body></html>
"""

# nehnutelnosti detail shape: Product.image is a list of ImageObjects.
NEH_DETAIL = """
<html><head>
<script type="application/ld+json">
{"@graph": [{"@type": "Product", "image": [
  {"@type": "ImageObject", "url": "https://img.unitedclassifieds.sk/foto/filters/Sv06HGItW_fss?st=AAA&ts=1&e=0"},
  {"@type": "ImageObject", "@id": "https://img.unitedclassifieds.sk/foto/filters/C-wJoPFUe_fss?st=BBB&ts=1&e=0"}
]}]}
</script></head><body></body></html>
"""


def test_extract_detail_image_urls_plain_strings_deduped_and_unescaped():
    assert gallery.extract_detail_image_urls(REALITY_DETAIL) == [
        "https://s.unitedclassifieds.sk/jul/M5mfgocuyf_fss?st=AAA&ts=1&e=0",
        "https://s.unitedclassifieds.sk/jul/MBmLNssgiZ_fss?st=BBB&ts=1&e=0",
    ]


def test_extract_detail_image_urls_image_objects():
    assert gallery.extract_detail_image_urls(NEH_DETAIL) == [
        "https://img.unitedclassifieds.sk/foto/filters/Sv06HGItW_fss?st=AAA&ts=1&e=0",
        "https://img.unitedclassifieds.sk/foto/filters/C-wJoPFUe_fss?st=BBB&ts=1&e=0",
    ]


def test_extract_detail_image_urls_none_present():
    assert gallery.extract_detail_image_urls("<html><body>no ld+json</body></html>") == []


def test_enrich_with_gallery_replaces_thumbnail():
    enriched = gallery.enrich_with_gallery(REALITY_DETAIL, _listing())
    assert enriched.image_urls == [
        "https://s.unitedclassifieds.sk/jul/M5mfgocuyf_fss?st=AAA&ts=1&e=0",
        "https://s.unitedclassifieds.sk/jul/MBmLNssgiZ_fss?st=BBB&ts=1&e=0",
    ]
    assert enriched.image_url == enriched.image_urls[0]


def test_enrich_with_gallery_without_gallery_keeps_listing():
    listing = _listing()
    assert gallery.enrich_with_gallery("<html></html>", listing) is listing


def test_fetch_gallery_falls_back_on_fetch_error(monkeypatch):
    listing = _listing()

    def boom(url, timeout=30):
        raise ScraperError("Failed to fetch")

    monkeypatch.setattr(gallery, "fetch_html", boom)
    assert gallery.fetch_gallery(listing, SearchConfig()) is listing


def test_fetch_gallery_enriches_via_fetch_html(monkeypatch):
    monkeypatch.setattr(gallery, "fetch_html", lambda url, timeout=30: NEH_DETAIL)
    enriched = gallery.fetch_gallery(_listing(), SearchConfig())
    assert len(enriched.image_urls) == 2
    assert enriched.image_url.endswith("Sv06HGItW_fss?st=AAA&ts=1&e=0")
