"""Run the local Facebook group collector (headed, manual login).

Usage:
    .venv\\Scripts\\python scripts\\fb_collect.py [--groups URL ...] [--scroll-steps N]

Log in in the browser window when asked. Never stores credentials.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.facebook_collector import FacebookLoginError, run_collector

load_dotenv(PROJECT_ROOT / ".env")


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect Facebook group posts locally.")
    parser.add_argument("--groups", nargs="*", default=None,
                        help="Group URLs (default: facebook.groups in config.yaml).")
    parser.add_argument("--scroll-steps", type=int, default=15,
                        help="Scroll steps per group (default 15).")
    parser.add_argument("--marketplace", action="store_true",
                        help="Also collect the Facebook Marketplace search.")
    parser.add_argument("--marketplace-query", default="",
                        help="Marketplace search query (default: prenájom bytu Bratislava).")
    parser.add_argument("--marketplace-radius", type=int, default=15,
                        help="Marketplace search radius in km (default 15). "
                             "Soft hint only; the city/state gate still applies.")
    parser.add_argument("--marketplace-sort", default="creation_time_descend",
                        help="Marketplace sortBy value (default: "
                             "creation_time_descend, i.e. newest first).")
    args = parser.parse_args()
    try:
        summary = run_collector(
            groups=args.groups or None,
            scroll_steps=args.scroll_steps,
            marketplace=args.marketplace,
            marketplace_query=args.marketplace_query,
            marketplace_radius=args.marketplace_radius,
            marketplace_sort=args.marketplace_sort,
        )
    except FacebookLoginError as exc:
        print(f"Login failed: {exc}", file=sys.stderr)
        return 3
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not summary.get("errors") else 1


if __name__ == "__main__":
    raise SystemExit(main())
