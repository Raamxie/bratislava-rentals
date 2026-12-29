from app.main import _apply_view_filters, _sort_listings
from app.models import Listing


def make(**kwargs):
    base = {"id": "1", "source": "nehnutelnosti", "title": "2+1 Ružinov", "url": "https://example.test/1"}
    base.update(kwargs)
    return Listing(**base)


def test_source_max_price_allin_and_photo_filters():
    items = [
        make(id="a", source="bazos", price=700, total_price=850, image_url="https://example.test/a.jpg"),
        make(id="b", source="nehnutelnosti", price=950, total_price=None, image_url=None),
        make(id="c", source="nehnutelnosti", price=None, total_price=None),
    ]
    assert [i.id for i in _apply_view_filters(items, source="bazos")] == ["a"]
    assert [i.id for i in _apply_view_filters(items, max_price=800)] == ["a"]
    assert [i.id for i in _apply_view_filters(items, allin_only=True)] == ["a"]
    assert [i.id for i in _apply_view_filters(items, has_photo=True)] == ["a"]


def test_availability_filters():
    items = [
        make(id="now", available_immediately=True),
        make(id="feb", available_from="2027-02-15"),
        make(id="apr", available_from="2027-04-01"),
        make(id="unknown"),
    ]
    assert [i.id for i in _apply_view_filters(items, available_now=True)] == ["now"]
    assert [i.id for i in _apply_view_filters(items, available_by="2027-03-01")] == ["now", "feb"]
    assert [i.id for i in _apply_view_filters(items, available_by="2027-02-01")] == ["now"]
    assert [i.id for i in _apply_view_filters(items, available_by="not-a-date")] == ["now", "feb", "apr", "unknown"]


def test_sort_price_total_and_dates_unknown_last():
    items = [
        make(id="hi", price=900, total_price=1000, score=10, posted_at="2026-12-20T10:00:00"),
        make(id="lo", price=600, total_price=None, score=20, posted_at="2026-12-25T10:00:00"),
        make(id="unknown", price=None, total_price=None, score=30, posted_at=None),
    ]
    assert [i.id for i in _sort_listings(items, "price_asc")] == ["lo", "hi", "unknown"]
    assert [i.id for i in _sort_listings(items, "price_desc")] == ["hi", "lo", "unknown"]
    # lo/unknown both lack total_price -> trailing group, score tie-break
    assert [i.id for i in _sort_listings(items, "total_asc")] == ["hi", "unknown", "lo"]
    assert [i.id for i in _sort_listings(items, "newest")] == ["lo", "hi", "unknown"]
    assert [i.id for i in _sort_listings(items, "oldest")] == ["hi", "lo", "unknown"]
    assert [i.id for i in _sort_listings(items, "score")] == ["unknown", "lo", "hi"]
