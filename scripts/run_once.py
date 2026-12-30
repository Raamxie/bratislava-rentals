"""Run one search from the command line and print the summary as JSON.

Usage:  py scripts/run_once.py
This is the entry point GitHub Actions will use in Phase 3.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.pipeline import run_search  # noqa: E402

load_dotenv(PROJECT_ROOT / ".env")


def main() -> int:
    result = run_search()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
