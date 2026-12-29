"""Local dashboard.

Run:  py -m app.main   ->  http://127.0.0.1:8000
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import load_config
from .facebook import parse_pasted_post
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
    state: dict[str, list[str]] | None = None,
) -> list[Listing]:
    state = state or {"saved": [], "hidden": []}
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
        if q and q.lower() not in f"{item.title} {item.district or ''} {item.category or ''}".lower():
            continue
        result.append(item)
    return result


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    q: str = Query(default=""),
    district: str = Query(default=""),
    furnished_only: bool = Query(default=False),
    layout: str = Query(default="all"),
    saved_only: bool = Query(default=False),
    show_hidden: bool = Query(default=False),
    summary: str = Query(default=""),
):
    listings = get_listings()
    state = load_user_state()
    visible = _apply_view_filters(
        listings,
        q=q,
        district=district,
        furnished_only=furnished_only,
        layout=layout,
        saved_only=saved_only,
        show_hidden=show_hidden,
        state=state,
    )
    districts = sorted({item.district for item in listings if item.district})
    updated_at = load_listings().get("updated_at")
    try:
        cfg = load_config().search
    except Exception:  # pragma: no cover - config always present locally
        cfg = None
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "listings": visible,
            "total": len(listings),
            "new_count": sum(1 for item in listings if item.is_new),
            "districts": districts,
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
            },
            "summary": summary,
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
    payload, new_ids = merge_listings(
        load_listings(DEFAULT_LISTINGS_PATH), [scored], DEFAULT_LISTINGS_PATH
    )
    state = "new" if new_ids else "already stored"
    return RedirectResponse(
        f"/?summary={quote(f'Facebook import saved ({state}), score {scored.score}.')}",
        status_code=303,
    )


@app.post("/api/listings/{listing_id}/save")
def toggle_save(listing_id: str):
    toggle_state(DEFAULT_STATE_PATH, listing_id, "saved")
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
