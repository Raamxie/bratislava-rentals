"""Render the dashboard as a static site for GitHub Pages.

Reads data/listings.json and renders app/templates/index.html with
static=True into docs/index.html (filters and saved/hidden run in the
browser via localStorage). Run by GitHub Actions after each search;
also runnable locally to preview:  py scripts/build_static.py
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jinja2 import Environment, FileSystemLoader  # noqa: E402

from app.config import load_config  # noqa: E402
from app.store import get_listings, load_listings  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_ROOT / "docs"


def main() -> int:
    listings = get_listings()
    try:
        cfg = load_config().search
    except Exception:
        cfg = None
    env = Environment(loader=FileSystemLoader(str(PROJECT_ROOT / "app" / "templates")))
    html = env.get_template("index.html").render(
        listings=listings,
        total=len(listings),
        new_count=sum(1 for item in listings if item.is_new),
        districts=sorted({item.district for item in listings if item.district}),
        sources=sorted({item.source for item in listings if item.source}),
        state={"saved": [], "hidden": []},
        updated_at=load_listings().get("updated_at"),
        config=cfg,
        filters={"q": "", "district": "", "furnished_only": False,
                 "layout": "all", "saved_only": False, "show_hidden": False,
                 "source": "all", "max_price": None, "available_by": "", "available_now": False,
                 "allin_only": False, "has_photo": False, "sort": "score"},
        summary="",
        static=True,
        # Public Worker URL (no secret); empty disables Discord posting.
        forum_proxy_url=os.environ.get("FORUM_PROXY_URL", "").strip(),
        # Relative path: Pages serves this site under a subpath
        # (/bratislava-rentals/), where an absolute /static/ 404s.
        static_base="static",
    )
    (OUT_DIR / "static").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "index.html").write_text(html, encoding="utf-8")
    shutil.copyfile(PROJECT_ROOT / "app" / "static" / "style.css",
                    OUT_DIR / "static" / "style.css")
    (OUT_DIR / ".nojekyll").write_text("", encoding="utf-8")
    print(f"wrote {OUT_DIR / 'index.html'} ({len(listings)} listings)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
