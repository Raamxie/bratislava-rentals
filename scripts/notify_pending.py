"""Notify stored listings not yet Discord-notified.

Run only after ``data/listings.json`` has been pushed: the scrape
itself stores new listings without notifying, so overlapping runs
cannot both claim the same flat. Claims (``notified_at``) are written
back to the store; the caller commits and pushes them.

Usage:
    py scripts/notify_pending.py [--listings-path PATH]

Exits 0 even when there was nothing pending. Exits 1 on error, in
which case no claims were written and the next run retries.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.notify_pending import backfill_notified_claims, notify_pending_listings  # noqa: E402

load_dotenv(PROJECT_ROOT / ".env")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listings-path", default=str(PROJECT_ROOT / "data" / "listings.json"))
    parser.add_argument("--backfill", action="store_true",
                        help="Claim all existing is_new entries as already "
                             "notified without sending (one-time rollout).")
    args = parser.parse_args(argv)
    if args.backfill:
        result = backfill_notified_claims(args.listings_path)
    else:
        result = notify_pending_listings(args.listings_path)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
