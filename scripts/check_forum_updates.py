"""Trigger the forum Worker's update check (used by GitHub Actions).

Reads FORUM_PROXY_URL and FORUM_PROXY_SECRET from the environment. Exits 0
when the Worker reports success, 1 otherwise (the workflow step is
continue-on-error, so a Worker outage never blocks the scrape commit).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.forum_proxy import check_updates  # noqa: E402


def main() -> int:
    # Pick up FORUM_PROXY_URL / FORUM_PROXY_SECRET from .env when run
    # locally; in GitHub Actions they come from the environment already.
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    result = check_updates()
    if result is None:
        print("Forum update check skipped: FORUM_PROXY_URL / FORUM_PROXY_SECRET not set or request failed.")
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
