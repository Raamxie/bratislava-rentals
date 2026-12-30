"""Local dashboard.

Run:  py -m app.main   ->  http://127.0.0.1:8000
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from pathlib import Path
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import load_config
from .facebook import parse_pasted_post
from .forum_proxy import post_favourite
from .filters import passes_hard_filters
from .models import Listing
from .pipeline import run_search
from .scoring import score_listing
from .store import (
    DEFAULT_LISTINGS_PATH,
    DEFAULT_STATE_PATH,
    get_listings,
    load_listings,
    load_user_state,
    merge_listings,
    toggle_state,
)

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI(title="Bratislava Rental Finder")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _apply_view_filters(
    listings: list[Listing],
    *,
    q: str = "",
    district: str = "",
    furnished_only: bool = False,
    layout: str = "all",
    saved_only: bool = False,
    show_hidden: bool = False,
    source: str = "all",
    max_price: float | None = None,
    available_by: str = "",
    available_now: bool = False,
    allin_only: bool = False,
    has_photo: bool = False,
    state: dict[str, list[str]] | None = None,
) -> list[Listing]:
    state = state or {"saved": [], "hidden": []}
    if available_by:
        try:
            date.fromisoformat(available_by)
        except ValueError:
            available_by = ""
    result = []
    for item in listings:
        if not show_hidden and item.id in state["hidden"]:
            continue
        if saved_only and item.id not in state["saved"]:
            continue
        if furnished_only and item.furnished is not True:
            continue
        if layout != "all" and item.layout_class != layout:
            continue
        if district and item.district != district:
            continue
        if source != "all" and item.source != source:
            continue
        if max_price is not None and max_price >= 0 and (item.price is None or item.price > max_price):
            continue
        if available_now and not item.available_immediately:
            continue
        if available_by and not (
            item.available_immediately
            or (item.available_from and item.available_from <= available_by)
        ):
            continue
        if allin_only and item.total_price is None:
            continue
        if has_photo and not item.image_url:
            continue
        if q and q.lower() not in f"{item.title} {item.district or ''} {item.category or ''}".lower():
            continue
        result.append(item)
    return result


def _sort_listings(listings: list[Listing], sort: str = "score") -> list[Listing]:
    """Sort for display. Unknown prices/dates always go last."""

    def _stamp(item: Listing) -> str:
        return item.posted_at or item.first_seen or item.last_seen or ""

    if sort == "price_asc":
        return sorted(listings, key=lambda i: (i.price is None, i.price if i.price is not None else 0.0, -i.score))
    if sort == "price_desc":
        return sorted(listings, key=lambda i: (i.price is None, -(i.price if i.price is not None else 0.0), -i.score))
    if sort == "total_asc":
        return sorted(listings, key=lambda i: (i.total_price is None, i.total_price if i.total_price is not None else 0.0, -i.score))
    if sort == "newest":
        known = sorted((i for i in listings if _stamp(i)), key=_stamp, reverse=True)
        return known + [i for i in listings if not _stamp(i)]
    if sort == "oldest":
        known = sorted((i for i in listings if _stamp(i)), key=_stamp)
        return known + [i for i in listings if not _stamp(i)]
    return sorted(listings, key=lambda i: -i.score)


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    q: str = Query(default=""),
    district: str = Query(default=""),
    furnished_only: bool = Query(default=False),
    layout: str = Query(default="all"),
    saved_only: bool = Query(default=False),
    show_hidden: bool = Query(default=False),
    source: str = Query(default="all"),
    max_price: float | None = Query(default=None),
    available_by: str = Query(default=""),
    available_now: bool = Query(default=False),
    allin_only: bool = Query(default=False),
    has_photo: bool = Query(default=False),
    sort: str = Query(default="score"),
    summary: str = Query(default=""),
):
    listings = get_listings()
    state = load_user_state()
    try:
        cfg = load_config().search
    except Exception:  # pragma: no cover - config always present locally
        cfg = None
    visible = _sort_listings(
        _apply_view_filters(
            listings,
            q=q,
            district=district,
            furnished_only=furnished_only,
            layout=layout,
            saved_only=saved_only,
            show_hidden=show_hidden,
            source=source,
            max_price=max_price,
            available_by=available_by,
            available_now=available_now,
            allin_only=allin_only,
            has_photo=has_photo,
            state=state,
        ),
        sort,
    )
    districts = sorted({item.district for item in listings if item.district})
    sources = sorted({item.source for item in listings if item.source})
    updated_at = load_listings().get("updated_at")
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "listings": visible,
            "total": len(listings),
            "new_count": sum(1 for item in listings if item.is_new),
            "districts": districts,
            "sources": sources,
            "state": state,
            "updated_at": updated_at,
            "config": cfg,
            "filters": {
                "q": q,
                "district": district,
                "furnished_only": furnished_only,
                "layout": layout,
                "saved_only": saved_only,
                "show_hidden": show_hidden,
                "source": source,
                "max_price": max_price,
                "available_by": available_by,
                "available_now": available_now,
                "allin_only": allin_only,
                "has_photo": has_photo,
                "sort": sort,
            },
            "summary": summary,
            "forum_proxy_url": os.environ.get("FORUM_PROXY_URL", "").strip(),
        },
    )


@app.get("/api/listings")
def api_listings() -> JSONResponse:
    return JSONResponse([item.to_dict() for item in get_listings()])


@app.post("/api/refresh")
async def api_refresh():
    """Run one search now (network call, so run it off the event loop)."""

    try:
        result = await asyncio.to_thread(run_search)
    except Exception as exc:  # surface the failure in the UI, don't crash
        return RedirectResponse(f"/?summary={quote(f'Search failed: {exc}')}", status_code=303)
    text = (
        f"Fetched {result['fetched']}, kept {result['kept']}, "
        f"{result['new']} new"
        + (f", verified {result['verified']}, {result['dead_removed']} dead links removed" if result.get("verified") else "")
        + (f", {result['notified']} Discord notifications" if result["notified"] else "")
        + (f" — errors: {'; '.join(result['errors'])}" if result["errors"] else "")
    )
    return RedirectResponse(f"/?summary={quote(text)}", status_code=303)


@app.post("/api/facebook/import")
def facebook_import(
    text: str = Form(...),
    url: str = Form(default=""),
    kind: str = Form(default="facebook_group"),
):
    """Manually import a pasted Facebook group / Marketplace post."""

    try:
        cfg = load_config()
    except Exception:  # pragma: no cover
        return RedirectResponse("/?summary=Config+load+failed", status_code=303)
    listing = parse_pasted_post(text, url=url, kind=kind, max_price=cfg.search.max_price)
    if listing is None:
        return RedirectResponse(
            "/?summary=" + quote("Could not parse that post: no plausible rent (€) found."),
            status_code=303,
        )
    kept, reason = passes_hard_filters(listing, cfg.search)
    if not kept:
        return RedirectResponse(
            "/?summary=" + quote(f"Parsed, but filtered out: {reason}"),
            status_code=303,
        )
    scored = score_listing(listing, cfg.search, cfg.scoring)
    payload, new_keys = merge_listings(
        load_listings(DEFAULT_LISTINGS_PATH), [scored], DEFAULT_LISTINGS_PATH
    )
    state = "new" if new_keys else "already stored"
    return RedirectResponse(
        f"/?summary={quote(f'Facebook import saved ({state}), score {scored.score}.')}",
        status_code=303,
    )


@app.post("/api/listings/{listing_id}/save")
def toggle_save(listing_id: str):
    was_saved = listing_id in load_user_state(DEFAULT_STATE_PATH)["saved"]
    toggle_state(DEFAULT_STATE_PATH, listing_id, "saved")
    if was_saved:
        # Unsave: leave any existing Discord forum post alone.
        return RedirectResponse("/", status_code=303)
    # Saving: create a forum post for every matching listing (keyed by
    # source:id, since bare ids can collide across sources). Best-effort:
    # the local save stands even if the Worker is unreachable.
    summary = None
    for item in get_listings():
        if item.id != listing_id:
            continue
        result = post_favourite(item.source, item.id)
        if result and result.get("thread_url"):
            summary = (
                f"Saved and posted to Discord forum: {result['thread_url']}"
                if not result.get("duplicate")
                else "Already posted to Discord forum."
            )
        elif result is None and summary is None:
            summary = "Saved locally, but the Discord post could not be sent (check FORUM_PROXY_URL)."
    if summary:
        return RedirectResponse(f"/?summary={quote(summary)}", status_code=303)
    return RedirectResponse("/", status_code=303)


@app.post("/api/listings/{listing_id}/hide")
def toggle_hide(listing_id: str):
    toggle_state(DEFAULT_STATE_PATH, listing_id, "hidden")
    return RedirectResponse("/", status_code=303)


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
