"""Resume-download notification.

The only visitor signal worth interrupting Swanith for: someone clicked the
resume download. Nothing is stored; the browser posts the source it landed
from (and its chat session, if it has one), and we forward one Telegram
message immediately.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import analytics, repo, telegram
from ..config import get_settings
from ..security import RateLimiter, client_ip, geo_from_headers, hash_ip

router = APIRouter(prefix="/api", tags=["resume"])

_download_limiter = RateLimiter(limit=10)
VISITOR_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class DownloadIn(BaseModel):
    source: str = "direct"
    visitorId: str | None = None
    sessionId: str | None = None


@router.post("/resume/download")
def resume_download(body: DownloadIn, request: Request) -> dict:
    if not _download_limiter.allow(f"resume:{hash_ip(client_ip(request))}"):
        raise HTTPException(status_code=429, detail="rate_limited")
    if body.visitorId is not None and not VISITOR_ID.match(body.visitorId):
        raise HTTPException(status_code=400, detail="bad_visitor_id")

    source = repo.ensure_source((body.source or "direct")[:40])
    settings = get_settings()
    if source["muted"] or not settings.telegram_on:
        return {"ok": True, "notified": False}

    session = None
    if body.sessionId:
        candidate = repo.get_session(body.sessionId)
        if candidate and (not body.visitorId or candidate["visitor_id"] == body.visitorId):
            session = candidate

    text = analytics.render_resume_download(
        source=source,
        session=session,
        visitor_id=body.visitorId,
        geo=geo_from_headers(dict(request.headers)),
    )
    notified = False
    for owner in settings.telegram_owner_ids:
        if telegram.send_message(owner, text):
            notified = True
    return {"ok": True, "notified": notified}
