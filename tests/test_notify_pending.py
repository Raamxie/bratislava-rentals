import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import merge_listings  # noqa: E402

from app.config import AppConfig  # noqa: E402
from app.models import Listing  # noqa: E402
from app.notify_pending import notify_pending_listings  # noqa: E402
from app.store import load_listings, save_listings  # noqa: E402


def _config(max_per_run=0):
    config = AppConfig()
    config.discord_enabled = True
    config.discord_max_per_run = max_per_run
    return config


def _rec(id_, *, is_new=True, notified_at=None, first_seen="2027-01-02T08:58:16+00:00",
         last_seen="2027-01-02T08:58:16+00:00", **overrides):
    rec = {"source": "bazos", "id": id_, "title": f"Byt {id_}",
           "url": f"https://reality.bazos.sk/inzerat/{id_}/x.php",
           "price": 720.0, "score": 95, "is_new": is_new,
           "notified_at": notified_at, "first_seen": first_seen,
           "last_seen": last_seen}
    rec.update(overrides)
    return rec


def _seed(path, *recs):
    save_listings(path, {"updated_at": None, "listings": list(recs)})


def test_claims_only_unnotified_new_listings(tmp_path):
    path = tmp_path / "listings.json"
    _seed(path, _rec("1"), _rec("2", is_new=False),
          _rec("3", notified_at="2027-01-02T09:00:00+00:00"))
    sent = []
    result = notify_pending_listings(
        path, config=_config(),
        notify_fn=lambda items, **kw: sent.extend(items) or list(items))
    assert result["pending"] == 1 and result["notified"] == 1
    assert result["notified_keys"] == ["bazos:1"] and result["changed"] is True
    stored = {x["id"]: x for x in load_listings(path)["listings"]}
    assert stored["1"]["is_new"] is False and stored["1"]["notified_at"]
    assert stored["2"]["notified_at"] is None  # not new: never claimed
    assert stored["3"]["notified_at"] == "2027-01-02T09:00:00+00:00"


def test_second_call_is_silent(tmp_path):
    path = tmp_path / "listings.json"
    _seed(path, _rec("1"))
    notify_pending_listings(path, config=_config(), notify_fn=lambda items, **kw: list(items))
    calls = []
    result = notify_pending_listings(
        path, config=_config(), notify_fn=lambda items, **kw: calls.append(items) or list(items))
    assert result == {"pending": 0, "notified": 0, "notified_keys": [], "changed": False}
    assert calls == []


def test_failed_send_leaves_listing_pending(tmp_path):
    path = tmp_path / "listings.json"
    _seed(path, _rec("1"))
    result = notify_pending_listings(path, config=_config(),
                                     notify_fn=lambda items, **kw: [])
    assert result["notified"] == 0 and result["changed"] is False
    stored = load_listings(path)["listings"][0]
    assert stored["is_new"] is True and stored["notified_at"] is None


def test_partial_send_claims_only_sent_listings(tmp_path):
    path = tmp_path / "listings.json"
    _seed(path, _rec("1"), _rec("2"))
    result = notify_pending_listings(
        path, config=_config(), notify_fn=lambda items, **kw: items[:1])
    assert result["notified_keys"] == ["bazos:1"]
    stored = {x["id"]: x for x in load_listings(path)["listings"]}
    assert stored["1"]["is_new"] is False
    assert stored["2"]["is_new"] is True and stored["2"]["notified_at"] is None


def test_max_per_run_leaves_remainder_pending(tmp_path):
    path = tmp_path / "listings.json"
    _seed(path, _rec("1"), _rec("2"), _rec("3"))
    result = notify_pending_listings(
        path, config=_config(max_per_run=1),
        notify_fn=lambda items, **kw: items[:kw["max_per_run"]])
    assert result["notified"] == 1
    assert len([x for x in load_listings(path)["listings"] if x["is_new"]]) == 2


def test_disabled_config_sends_nothing(tmp_path):
    path = tmp_path / "listings.json"
    _seed(path, _rec("1"))
    config = _config()
    config.discord_enabled = False
    result = notify_pending_listings(path, config=config, notify_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not send")))
    assert result["changed"] is False


def test_backfill_claims_existing_new_entries_without_sending(tmp_path):
    # Stores written before notified_at existed: is_new entries were
    # already notified in-run, so the rollout backfill must claim
    # them at first_seen instead of letting notify_pending re-send.
    from app.notify_pending import backfill_notified_claims

    path = tmp_path / "listings.json"
    _seed(path, _rec("1"), _rec("2", is_new=False),
          _rec("3", notified_at="2027-01-02T09:00:00+00:00"))
    result = backfill_notified_claims(path)
    assert result == {"backfilled": 1, "changed": True}
    stored = {x["id"]: x for x in load_listings(path)["listings"]}
    assert stored["1"]["is_new"] is False
    assert stored["1"]["notified_at"] == "2027-01-02T08:58:16+00:00"
    assert stored["2"]["notified_at"] is None
    assert stored["3"]["notified_at"] == "2027-01-02T09:00:00+00:00"
    # Idempotent: a second backfill claims nothing.
    assert backfill_notified_claims(path) == {"backfilled": 0, "changed": False}


def test_overlapping_runs_merge_to_one_notification(tmp_path):
    # Two runs starting from the same empty store both detect the
    # flat as new. After the semantic merge, pending-notify must
    # send exactly one Discord message.
    base = {"updated_at": None, "listings": []}
    local = {"updated_at": None, "listings": [_rec(
        "199012693", first_seen="2027-01-02T09:02:11+00:00",
        last_seen="2027-01-02T09:02:11+00:00")]}
    remote = {"updated_at": None, "listings": [_rec("199012693")]}
    path = tmp_path / "listings.json"
    save_listings(path, merge_listings.merge_payloads(base, local, remote))
    sent = []
    result = notify_pending_listings(
        path, config=_config(), notify_fn=lambda items, **kw: sent.extend(items) or list(items))
    assert result["notified"] == 1 and len(sent) == 1
    stored = load_listings(path)["listings"][0]
    assert stored["first_seen"] == "2027-01-02T08:58:16+00:00"
    assert stored["is_new"] is False and stored["notified_at"]
