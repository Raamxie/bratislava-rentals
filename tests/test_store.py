import json

from app.models import Listing
from app.store import merge_listings


def _listing(id_: str, price: float = 800.0) -> Listing:
    return Listing(
        id=id_, source="bazos", title="Byt", url=f"https://reality.bazos.sk/inzerat/{id_}/x.php",
        price=price,
    )


def test_merge_preserves_existing_by_default(tmp_path):
    path = tmp_path / "listings.json"
    existing = {"updated_at": None, "listings": [_listing("1").to_dict()]}
    payload, new_keys = merge_listings(existing, [], path)
    assert [item["id"] for item in payload["listings"]] == ["1"]
    assert new_keys == []


def test_merge_returns_source_qualified_keys(tmp_path):
    # Same bare id from a different source is a different listing.
    path = tmp_path / "listings.json"
    existing = {"updated_at": None, "listings": [_listing("1").to_dict()]}
    other_source = Listing(id="1", source="reality", title="Byt",
                           url="https://www.reality.sk/1", price=700.0)
    payload, new_keys = merge_listings(existing, [other_source], path)
    assert new_keys == ["reality:1"]
    assert len(payload["listings"]) == 2


def test_new_listing_starts_unnotified_and_refresh_preserves_claim(tmp_path):
    path = tmp_path / "listings.json"
    payload, new_keys = merge_listings({"updated_at": None, "listings": []},
                                       [_listing("1")], path)
    assert new_keys == ["bazos:1"]
    assert payload["listings"][0]["is_new"] is True
    assert payload["listings"][0]["notified_at"] is None

    # Claim the notification, then refresh the same key: the claim
    # must survive, or notify_pending would send it again.
    claimed = _listing("1").to_dict()
    claimed.update(is_new=False, notified_at="2027-01-02T09:30:00+00:00")
    payload, new_keys = merge_listings(
        {"updated_at": None, "listings": [claimed]}, [_listing("1", price=810.0)], path)
    assert new_keys == []
    assert payload["listings"][0]["is_new"] is False
    assert payload["listings"][0]["notified_at"] == "2027-01-02T09:30:00+00:00"
    assert payload["listings"][0]["price"] == 810.0


def test_merge_prunes_dead_keys(tmp_path):
    path = tmp_path / "listings.json"
    existing = {
        "updated_at": None,
        "listings": [_listing("1").to_dict(), _listing("2").to_dict()],
    }
    payload, _ = merge_listings(existing, [_listing("2")], path, prune_keys={"bazos:1"})
    assert [item["id"] for item in payload["listings"]] == ["2"]
    # The pruned key stays gone on disk.
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert [item["id"] for item in on_disk["listings"]] == ["2"]
