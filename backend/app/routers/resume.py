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
from ..device import parse_ua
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
    ip_hash = hash_ip(client_ip(request))
    if not _download_limiter.allow(f"resume:{ip_hash}"):
        raise HTTPException(status_code=429, detail="rate_limited")
    if body.visitorId is not None and not VISITOR_ID.match(body.visitorId):
        raise HTTPException(status_code=400, detail="bad_visitor_id")

    source = repo.ensure_source((body.source or "direct")[:40])
    settings = get_settings()
    dev = parse_ua(request.headers.get("user-agent"))
    geo = geo_from_headers(dict(request.headers))

    session = None
    if body.sessionId:
        candidate = repo.get_session(body.sessionId)
        if candidate and (not body.visitorId or candidate["visitor_id"] == body.visitorId):
            session = candidate

    # Always record analytics even if the source is muted or Telegram is off.
    if body.visitorId:
        repo.record_action(
            visitor_id=body.visitorId,
            source_id=source["id"],
            action="resume_download",
            session_id=session["id"] if session else None,
            name=session.get("name") if session else None,
            organization=session.get("organization") if session else None,
            device=dev,
            geo=geo,
            ip_hash=ip_hash,
        )

    if source["muted"] or not settings.telegram_on:
        return {"ok": True, "notified": False}

    text = analytics.render_resume_download(
        source=source,
        session=session,
        visitor_id=body.visitorId,
        geo=geo,
        device=dev,
    )
    notified = False
    for owner in settings.telegram_owner_ids:
        if telegram.send_message(owner, text):
            notified = True
    return {"ok": True, "notified": notified}
