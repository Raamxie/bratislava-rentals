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
    payload, new_ids = merge_listings(existing, [], path)
    assert [item["id"] for item in payload["listings"]] == ["1"]
    assert new_ids == []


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
