"""Tests for scripts/merge_listings.py (three-way semantic merge)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import merge_listings  # noqa: E402


def _rec(**overrides):
    rec = {"source": "facebook_marketplace", "id": "1", "title": "Flat",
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
