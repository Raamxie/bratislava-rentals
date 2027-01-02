"""Three-way merge of data/listings.json by ``source:id`` key.

Both the local Facebook collector (run_facebook.bat) and the GitHub
Actions bot regenerate this file, so a textual rebase routinely conflicts
even though the underlying changes are disjoint. This merges the two
generated versions semantically instead:

* keys present on only one side *and not in base* are kept as-is
  (new Facebook listings from the local run, or cloud listings the
  bot found);
* a key present in base but missing on one side was deliberately
  pruned by that side (verified dead, or failing the current filter
  rules -- both writers only drop keys via explicit prune lists in
  ``app.store.merge_listings``), so the deletion wins. Field-merging
  a deleted record against ``None`` must never resurrect it: a
  missing side reads as "changed on every field", which used to
  strip every unchanged field -- including ``id``/``source``/
  ``title``/``url`` -- and leave an empty stub that crashed the
  dashboard build (failed scheduled run 2026-12-31T00:55Z);
* for shared keys, a field changed on only one side wins;
* if both sides changed a field, timestamps take the later value
  (``first_seen`` takes the earlier), ``image_url`` takes the side with
  the fresher ``last_seen`` (Facebook signed URLs rotate), and anything
  else aborts loudly so a human can decide;
* a key added independently on both sides (not in base) is
  field-merged the same way, so overlapping runs discovering the same
  listing do not reset ``first_seen`` and re-notify it.

Usage:
    py scripts/merge_listings.py BASE_REF LOCAL_REF REMOTE_REF [OUT_PATH]

BASE_REF is the merge-base of the two divergent commits; the payloads are
read with ``git show <ref>:data/listings.json``. Output defaults to
``data/listings.json`` and is sorted by -score, matching
``app.store.merge_listings``.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.scraper.topreality import detail_slug as _topreality_detail_slug  # noqa: E402

_MISSING = object()
# Fields where the later timestamp is the fresher fact (first_seen: earlier).
_MAX_TS = {"last_seen", "verified_at", "posted_at", "available_from", "notified_at"}
_MIN_TS = {"first_seen"}
# ``app.models.Listing`` requires these (no defaults); a merged record
# without them cannot be loaded by the dashboard at all.
_REQUIRED_FIELDS = ("id", "source", "title", "url")


def load_payload(ref: str) -> dict:
    out = subprocess.run(
        ["git", "show", f"{ref}:data/listings.json"],
        cwd=PROJECT_ROOT, capture_output=True, check=True,
    )
    return json.loads(out.stdout.decode("utf-8"))


def _by_key(payload: dict) -> dict[str, dict]:
    listings = payload.get("listings") if isinstance(payload, dict) else None
    if not isinstance(listings, list):
        raise ValueError(f"payload has no listings list: {payload!r:.120}")
    by_key: dict[str, dict] = {}
    for rec in listings:
        if not isinstance(rec, dict) or not rec.get("source") or not rec.get("id"):
            raise ValueError(f"listing without source/id in payload: {rec!r:.200}")
        by_key[f"{rec['source']}:{rec['id']}"] = rec
    return by_key


def _validate_payload(payload: dict) -> None:
    """Refuse to emit a payload the dashboard cannot load.

    ``main`` calls this (via ``merge_payloads``) before writing, so a
    merge bug fails the commit step loudly -- and the caller aborts
    the rebase -- instead of committing a corrupt ``listings.json``
    that only crashes downstream in ``build_static``.
    """
    listings = payload.get("listings") if isinstance(payload, dict) else None
    if not isinstance(listings, list):
        raise ValueError(f"merged payload has no listings list: {payload!r:.120}")
    for rec in listings:
        if not isinstance(rec, dict):
            raise ValueError(f"merged listing is not an object: {rec!r:.200}")
        for field in _REQUIRED_FIELDS:
            value = rec.get(field)
            if not isinstance(value, str) or not value:
                raise ValueError(
                    f"merged listing missing required field {field!r}: {rec!r:.200}")


def merge_record(key: str, base: dict | None, local: dict | None,
                 remote: dict | None) -> dict:
    if base is not None and (local is None or remote is None):
        # Deletion, not a field change: handled by merge_payloads
        # (deletion wins). Field-merging against None would drop
        # every unchanged field from the surviving copy.
        raise ValueError(
            f"merge_record called for deleted key {key!r}; "
            "deletions must be handled by merge_payloads")
    out: dict = {}
    # Preserve original field order (dataclass order) so the merged file
    # diffs cleanly against both parents.
    fields = list(dict.fromkeys(
        f for rec in (base, local, remote) if rec for f in rec))
    for field in fields:
        bv = base.get(field, _MISSING) if base else _MISSING
        lv = local.get(field, _MISSING) if local else _MISSING
        rv = remote.get(field, _MISSING) if remote else _MISSING
        if lv == bv and rv == bv:
            value = lv
        elif lv == bv:
            value = rv
        elif rv == bv:
            value = lv
        elif lv == rv:
            value = lv
        elif field in _MAX_TS:
            values = [v for v in (lv, rv) if v is not _MISSING and v is not None]
            value = max(values) if values else None
        elif field in _MIN_TS:
            values = [v for v in (lv, rv) if v is not _MISSING and v is not None]
            value = min(values) if values else None
        elif field == "is_new":
            # Already notified on either side => not new again.
            present = [v for v in (lv, rv) if v is not _MISSING]
            value = all(present) if present else _MISSING
        elif field == "verified":
            present = [v for v in (lv, rv) if v is not _MISSING]
            if True in present:
                value = True
            elif False in present:
                value = False
            else:
                value = present[0] if present else _MISSING
        elif field == "image_url":
            # Signed Facebook URLs: keep the one from the fresher scrape.
            value = lv if ((local or {}).get("last_seen") or "") >= \
                ((remote or {}).get("last_seen") or "") else rv
        else:
            raise ValueError(
                f"unresolved both-changed field {field!r} for {key}: "
                f"base={bv!r} local={lv!r} remote={rv!r}")
        if value is not _MISSING:
            out[field] = value
    return out


def _canonicalize_topreality_records(records: list[dict]) -> list[dict]:
    """Rewrite topreality ids to the canonical URL slug and collapse.

    Overlapping runs can add the same flat under two different keys:
    one run checked out before the slug-id change (numeric ``-r<id>``)
    and another after (slug). A plain key union keeps both copies,
    which the next pipeline run then has to self-heal. Canonicalizing
    here makes the two copies share a key; keep the earliest
    ``first_seen`` (and, on a tie, the fresher ``last_seen``).
    """

    by_key: dict[str, dict] = {}
    for rec in records:
        rec = dict(rec)
        if rec.get("source") == "topreality" and isinstance(rec.get("url"), str):
            slug = _topreality_detail_slug(rec["url"])
            if slug:
                rec["id"] = slug
        key = f"{rec.get('source')}:{rec.get('id')}"
        current = by_key.get(key)
        if current is None or (rec.get("first_seen") or "") < (current.get("first_seen") or "") \
                or ((rec.get("first_seen") or "") == (current.get("first_seen") or "")
                    and (rec.get("last_seen") or "") > (current.get("last_seen") or "")):
            by_key[key] = rec
    return list(by_key.values())


def _merge_both_added(key: str, local: dict, remote: dict) -> dict:
    """Merge a key added independently on both sides (not in base).

    Two overlapping runs can discover the same listing minutes apart.
    Keeping the local copy wholesale (the old behaviour) reset
    ``first_seen`` to the later run, so the next pipeline run saw the
    listing as brand new and re-notified it. Field-merge instead:
    timestamps take the later value except ``first_seen``, which
    takes the earlier. If a non-timestamp field genuinely conflicts
    (e.g. one run enriched the detail page), keep the fresher
    ``last_seen`` record but still preserve the earliest
    ``first_seen``.
    """

    try:
        return merge_record(key, None, local, remote)
    except ValueError:
        # Genuine non-timestamp conflict: keep the fresher record,
        # but never let it resurrect an earlier discovery or lose
        # notification/verification facts the other side already had.
        fresher = local if (local.get("last_seen") or "") >= \
            (remote.get("last_seen") or "") else remote
        out = dict(fresher)
        for field in _MAX_TS:
            values = [rec.get(field) for rec in (local, remote) if rec.get(field)]
            if values:
                out[field] = max(values)
        earliest = [rec.get("first_seen") for rec in (local, remote)
                    if rec.get("first_seen")]
        if earliest:
            out["first_seen"] = min(earliest)
        if any("is_new" in rec for rec in (local, remote)):
            out["is_new"] = all(rec["is_new"] for rec in (local, remote)
                                 if "is_new" in rec)
        present_verified = [rec["verified"] for rec in (local, remote)
                            if "verified" in rec]
        if True in present_verified:
            out["verified"] = True
        elif False in present_verified:
            out["verified"] = False
        return out


def merge_payloads(base: dict, local: dict, remote: dict) -> dict:
    """Merge three parsed listings payloads into one."""
    b, l, r = _by_key(base), _by_key(local), _by_key(remote)
    # Base order, then local-only, then remote-only; stable sort by -score.
    ordered = list(b) + [k for k in l if k not in b] + \
        [k for k in r if k not in b and k not in l]
    merged: dict[str, dict] = {}
    for key in ordered:
        if key in b and key in l and key in r:
            merged[key] = merge_record(key, b[key], l[key], r[key])
        elif key in l and key in r:
            merged[key] = _merge_both_added(key, l[key], r[key])
        elif key in b:
            # In base but missing on one side (or both): that side
            # pruned it deliberately -- deletion wins, see module
            # docstring. Never resurrect it from the other side.
            continue
        elif key in l:
            merged[key] = l[key]
        elif key in r:
            merged[key] = r[key]
    payload = {
        "updated_at": max(local.get("updated_at") or "",
                          remote.get("updated_at") or "") or None,
        "listings": sorted(
            _canonicalize_topreality_records(list(merged.values())),
            key=lambda x: -x.get("score", 0)),
    }
    _validate_payload(payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_ref", help="merge-base commit")
    parser.add_argument("local_ref", help="commit with the local collection")
    parser.add_argument("remote_ref", help="commit with the bot's update")
    parser.add_argument("out_path", nargs="?", default=str(
        PROJECT_ROOT / "data" / "listings.json"))
    args = parser.parse_args(argv)

    base = load_payload(args.base_ref)
    local = load_payload(args.local_ref)
    remote = load_payload(args.remote_ref)
    try:
        payload = merge_payloads(base, local, remote)
    except ValueError as exc:
        print(f"merge_listings: {exc}", file=sys.stderr)
        return 1
    Path(args.out_path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"merged {len(base['listings'])} + {len(local['listings'])} + "
          f"{len(remote['listings'])} -> {len(payload['listings'])} listings, "
          f"wrote {args.out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
