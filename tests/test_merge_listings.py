"""Tests for scripts/merge_listings.py (three-way semantic merge)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import merge_listings  # noqa: E402


def _payload(*listings):
    return {"updated_at": "2026-12-30T05:05:38+00:00", "listings": list(listings)}


def _rec(**overrides):
    rec = {"source": "facebook_marketplace", "id": "1", "title": "Flat",
           "url": "https://example.test/1",
           "price": 500.0, "score": 10, "image_url": "https://img/old",
           "verified": None, "verified_at": None,
           "first_seen": "2026-12-29T00:00:00+00:00",
           "last_seen": "2026-12-29T00:00:00+00:00", "is_new": True}
    rec.update(overrides)
    return rec


def test_one_sided_change_wins():
    base = _rec()
    local = _rec(last_seen="2026-12-30T05:05:38+00:00", is_new=False,
                 image_url="https://img/fresh")
    remote = _rec(last_seen="2026-12-30T05:02:05+00:00",
                  verified_at="2026-12-30T05:01:39+00:00")
    merged = merge_listings.merge_record("facebook_marketplace:1", base, local, remote)
    assert merged["last_seen"] == "2026-12-30T05:05:38+00:00"  # both changed -> max
    assert merged["is_new"] is False  # only local changed
    assert merged["image_url"] == "https://img/fresh"  # only local changed
    assert merged["verified_at"] == "2026-12-30T05:01:39+00:00"  # only remote changed
    assert merged["first_seen"] == base["first_seen"]


def test_both_changed_image_url_prefers_fresher_last_seen():
    base = _rec()
    local = _rec(image_url="https://img/local", last_seen="2026-12-30T05:05:38+00:00")
    remote = _rec(image_url="https://img/remote", last_seen="2026-12-30T05:02:05+00:00")
    merged = merge_listings.merge_record("facebook_marketplace:1", base, local, remote)
    assert merged["image_url"] == "https://img/local"


def test_both_changed_non_timestamp_field_aborts():
    base, local, remote = _rec(), _rec(price=510.0), _rec(price=520.0)
    try:
        merge_listings.merge_record("facebook_marketplace:1", base, local, remote)
    except ValueError as exc:
        assert "price" in str(exc)
    else:
        raise AssertionError("expected ValueError for conflicting price")


def test_payload_unions_keys_and_takes_max_updated_at():
    base = {"updated_at": "2026-12-30T04:49:18+00:00", "listings": [_rec()]}
    local = {"updated_at": "2026-12-30T05:05:38+00:00",
             "listings": [_rec(last_seen="2026-12-30T05:05:38+00:00"),
                          _rec(source="facebook_group", id="2", score=20)]}
    remote = {"updated_at": "2026-12-30T05:02:05+00:00",
              "listings": [_rec(last_seen="2026-12-30T05:02:05+00:00")]}
    merged = merge_listings.merge_payloads(base, local, remote)
    assert merged["updated_at"] == "2026-12-30T05:05:38+00:00"
    assert len(merged["listings"]) == 2
    assert merged["listings"][0]["id"] == "2"  # sorted by -score
    assert merged["listings"][1]["last_seen"] == "2026-12-30T05:05:38+00:00"


def test_deletion_by_remote_wins_over_unchanged_local():
    # Regression for the failed scheduled run 2026-12-31T00:55Z: a
    # refilter pushed mid-scrape deleted 44 base listings while the
    # bot's commit preserved them. Field-merging against the missing
    # side used to strip every unchanged field and emit {} stubs.
    base = _payload(_rec())
    local = _payload(_rec(last_seen="2026-12-30T05:05:38+00:00", is_new=False))
    remote = _payload()  # key pruned
    merged = merge_listings.merge_payloads(base, local, remote)
    assert merged["listings"] == []


def test_deletion_by_local_wins_and_new_keys_on_either_side_are_kept():
    base = _payload(_rec(), _rec(source="bazos", id="gone", url="https://example.test/gone"))
    local = _payload(_rec(), _rec(source="bazos", id="new-local",
                                  url="https://example.test/new-local"))
    remote = _payload(_rec(), _rec(source="reality", id="new-remote",
                                   url="https://example.test/new-remote"))
    merged = merge_listings.merge_payloads(base, local, remote)
    ids = {(x["source"], x["id"]) for x in merged["listings"]}
    assert ids == {("facebook_marketplace", "1"), ("bazos", "new-local"),
                   ("reality", "new-remote")}


def test_merge_record_with_missing_side_aborts_instead_of_stubbing():
    for local, remote in ((None, _rec()), (_rec(), None)):
        try:
            merge_listings.merge_record("facebook_marketplace:1", _rec(), local, remote)
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError for deleted key")


def _topreality(**overrides):
    rec = _rec(source="topreality", id="9445519",
               title="PRENÁJOM | Priestranný 2-izbový byt … Fialová",
               url="https://www.topreality.sk/prenajom-priestranny-2-izbovy-byt-"
                   "s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova-r9445519.html",
               price=800.0, area=59.0, score=34)
    rec.update(overrides)
    return rec


def test_merge_collapses_topreality_numeric_and_slug_copies():
    # Regression for the 2027-01-02T08:45Z bot commit: two overlapping
    # runs added the same flat, one under the pre-fix numeric id and
    # one under the post-fix slug id. The union must emit one slug
    # entry, keeping the earliest first_seen.
    slug = ("prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-"
            "a-garazovym-statim-slnecnice-fialova")
    base = _payload()
    local = _payload(_topreality(first_seen="2027-01-02T08:41:36+00:00",
                                 last_seen="2027-01-02T08:41:36+00:00"))
    remote = _payload(_topreality(id=slug, first_seen="2027-01-02T08:45:40+00:00",
                                  last_seen="2027-01-02T08:45:40+00:00"))
    merged = merge_listings.merge_payloads(base, local, remote)
    assert len(merged["listings"]) == 1
    assert merged["listings"][0]["id"] == slug
    assert merged["listings"][0]["first_seen"] == "2027-01-02T08:41:36+00:00"


def test_merge_canonicalizes_one_sided_numeric_topreality_id():
    merged = merge_listings.merge_payloads(
        _payload(), _payload(_topreality()), _payload())
    assert merged["listings"][0]["id"].startswith("prenajom-priestranny-")


def test_merge_one_side_migrating_numeric_to_slug_keeps_one_entry():
    # Base stores the numeric id; one side has already migrated the
    # same record to the slug, the other still has the numeric id.
    # The numeric key must not be resurrected as a second copy.
    slug = "prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova"
    seen = "2027-01-02T08:41:36+00:00"
    base = _payload(_topreality(first_seen=seen, last_seen=seen))
    local = _payload(_topreality(id=slug, first_seen=seen, last_seen="2027-01-02T08:45:40+00:00"))
    remote = _payload(_topreality(first_seen=seen, last_seen=seen))
    merged = merge_listings.merge_payloads(base, local, remote)
    assert len(merged["listings"]) == 1
    assert merged["listings"][0]["id"] == slug
    assert merged["listings"][0]["first_seen"] == seen


def test_merge_one_side_still_numeric_while_base_is_slug():
    # Mirror image: base already slugified, one side still carries the
    # numeric id. Canonicalization must collapse it back to the slug.
    slug = "prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova"
    seen = "2027-01-02T08:41:36+00:00"
    base = _payload(_topreality(id=slug, first_seen=seen, last_seen=seen))
    local = _payload(_topreality(first_seen=seen, last_seen="2027-01-02T08:45:40+00:00"))
    remote = _payload(_topreality(id=slug, first_seen=seen, last_seen=seen))
    merged = merge_listings.merge_payloads(base, local, remote)
    assert len(merged["listings"]) == 1
    assert merged["listings"][0]["id"] == slug
    assert merged["listings"][0]["first_seen"] == seen


def test_merge_collapse_keeps_earliest_first_seen_regardless_of_side():
    # Slug copy is the earlier one here; the numeric copy must not win
    # just because its side is listed first.
    slug = "prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova"
    local = _payload(_topreality(first_seen="2027-01-02T08:45:40+00:00",
                                 last_seen="2027-01-02T08:45:40+00:00"))
    remote = _payload(_topreality(id=slug, first_seen="2027-01-02T08:41:36+00:00",
                                  last_seen="2027-01-02T08:41:36+00:00"))
    merged = merge_listings.merge_payloads(_payload(), local, remote)
    assert len(merged["listings"]) == 1
    assert merged["listings"][0]["first_seen"] == "2027-01-02T08:41:36+00:00"


def test_merge_does_not_collapse_distinct_topreality_flats():
    other = _topreality(
        id="9481771",
        url="https://www.topreality.sk/herrys-na-prenajom-prijemne-zariadeny-"
            "2-izbovy-byt-s-balkonom-r9481771.html",
        title="HERRYS – Na prenájom príjemne zariadený 2-izbový byt",
    )
    merged = merge_listings.merge_payloads(
        _payload(), _payload(_topreality()), _payload(other))
    assert {x["id"] for x in merged["listings"]} == {
        "prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova",
        "herrys-na-prenajom-prijemne-zariadeny-2-izbovy-byt-s-balkonom",
    }


def test_merge_leaves_non_topreality_r_html_urls_untouched():
    rec = _rec(source="bazos", id="123",
               url="https://www.topreality.sk/some-flat-r123.html")
    merged = merge_listings.merge_payloads(_payload(), _payload(rec), _payload())
    assert merged["listings"][0]["id"] == "123"


def test_merge_leaves_topreality_record_without_slug_untouched():
    rec = _topreality(id="42", url="https://www.topreality.sk/bratislava/byty/")
    merged = merge_listings.merge_payloads(_payload(), _payload(rec), _payload())
    assert merged["listings"][0]["id"] == "42"


def test_merge_shared_topreality_key_keeps_one_sided_field_change():
    slug = "prenajom-priestranny-2-izbovy-byt-s-balkonom-klimatizaciou-a-garazovym-statim-slnecnice-fialova"
    base = _payload(_topreality(id=slug))
    local = _payload(_topreality(id=slug, last_seen="2027-01-02T08:45:40+00:00", is_new=False))
    remote = _payload(_topreality(id=slug))
    merged = merge_listings.merge_payloads(base, local, remote)
    assert len(merged["listings"]) == 1
    assert merged["listings"][0]["last_seen"] == "2027-01-02T08:45:40+00:00"
    assert merged["listings"][0]["is_new"] is False


def test_merge_payloads_rejects_record_missing_required_fields():
    # A one-sided new record copied as-is must not be written if the
    # dashboard could not load it.
    bad = _rec(id="bad")
    del bad["url"]
    try:
        merge_listings.merge_payloads(_payload(), _payload(bad), _payload())
    except ValueError as exc:
        assert "url" in str(exc)
    else:
        raise AssertionError("expected ValueError for missing url")
