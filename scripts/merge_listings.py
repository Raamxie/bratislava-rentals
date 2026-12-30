"""Three-way merge of data/listings.json by ``source:id`` key.

Both the local Facebook collector (run_facebook.bat) and the GitHub
Actions bot regenerate this file, so a textual rebase routinely conflicts
even though the underlying changes are disjoint. This merges the two
generated versions semantically instead:

* keys present on only one side are kept as-is (new Facebook listings
  from the local run, or cloud listings the bot found);
* for shared keys, a field changed on only one side wins;
* if both sides changed a field, timestamps take the later value
  (``first_seen`` takes the earlier), ``image_url`` takes the side with
  the fresher ``last_seen`` (Facebook signed URLs rotate), and anything
  else aborts loudly so a human can decide.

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

_MISSING = object()
# Fields where the later timestamp is the fresher fact (first_seen: earlier).
_MAX_TS = {"last_seen", "verified_at", "posted_at", "available_from"}
_MIN_TS = {"first_seen"}


def load_payload(ref: str) -> dict:
    out = subprocess.run(
        ["git", "show", f"{ref}:data/listings.json"],
        cwd=PROJECT_ROOT, capture_output=True, check=True,
    )
    return json.loads(out.stdout.decode("utf-8"))


def _by_key(payload: dict) -> dict[str, dict]:
    return {f"{x['source']}:{x['id']}": x for x in payload["listings"]}


def merge_record(key: str, base: dict | None, local: dict | None,
                 remote: dict | None) -> dict:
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
            value = max(v for v in (lv, rv) if v is not _MISSING)
        elif field in _MIN_TS:
            value = min(v for v in (lv, rv) if v is not _MISSING)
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
        elif key in b and key in l:
            merged[key] = merge_record(key, b[key], l[key], None)
        elif key in b and key in r:
            merged[key] = merge_record(key, b[key], None, r[key])
        elif key in l:
            merged[key] = l[key]
        elif key in r:
            merged[key] = r[key]
        # In base only: both sides dropped it -> stays dropped.
    return {
        "updated_at": max(local.get("updated_at") or "",
                          remote.get("updated_at") or "") or None,
        "listings": sorted(merged.values(), key=lambda x: -x.get("score", 0)),
    }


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
