"""Admin API for sources. Admin-key protected.

The Telegram bot is the primary interface; this exists so links can also be
managed programmatically.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import repo
from ..config import campaign_url
from ..security import require_admin

router = APIRouter(prefix="/api", tags=["admin"], dependencies=[Depends(require_admin)])


class SourceIn(BaseModel):
    slug: str = Field(min_length=1, max_length=40)
    label: str | None = Field(default=None, max_length=80)


class MuteIn(BaseModel):
    muted: bool = True


@router.get("/sources")
def sources() -> dict:
    rows = repo.list_sources()
    return {
        "ok": True,
        "count": len(rows),
        "rows": [{**row, "url": campaign_url(row["slug"])} for row in rows],
    }


@router.post("/sources")
def create_source(body: SourceIn) -> dict:
    source = repo.ensure_source(body.slug, body.label, created_by="api")
    return {"ok": True, "source": source, "url": campaign_url(source["slug"])}


@router.post("/sources/{slug}/mute")
def mute_source(slug: str, body: MuteIn) -> dict:
    source = repo.set_source_muted(slug, body.muted)
    if not source:
        raise HTTPException(status_code=404, detail="unknown_source")
    return {"ok": True, "source": source}


@router.get("/analytics/summary")
def analytics_summary(
    days: int | None = None,
    source: str | None = None,
    device: str | None = None,
    action: str | None = None,
) -> dict:
    return {
        "ok": True,
        "summary": repo.analytics_summary(
            days=days,
            source_slug=source,
            device_type=(device or "").lower() or None,
            action=(action or "").lower() or None,
        ),
    }


@router.get("/analytics/visitors")
def analytics_visitors(
    limit: int = 25,
    page: int = 0,
    action: str = "all",
    days: int | None = None,
    source: str | None = None,
    device: str | None = None,
) -> dict:
    rows, total = repo.recent_visitors(
        limit=max(1, min(limit, 100)),
        page=max(0, page),
        action=action.lower(),
        days=days,
        source_slug=source,
        device_type=(device or "").lower() or None,
    )
    return {"ok": True, "total": total, "page": max(0, page), "rows": rows}


@router.get("/analytics/downloads")
def analytics_downloads(
    limit: int = 25,
    page: int = 0,
    days: int | None = None,
    source: str | None = None,
    device: str | None = None,
) -> dict:
    rows, total = repo.recent_downloads(
        limit=max(1, min(limit, 100)),
        page=max(0, page),
        days=days,
        source_slug=source,
        device_type=(device or "").lower() or None,
    )
    return {"ok": True, "total": total, "page": max(0, page), "rows": rows}
