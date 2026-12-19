"""Telegram webhook.

Only requests carrying the exact secret header are processed. The update is
handled in the background so Telegram always gets its 200 quickly.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request

from ..bot import handle_update
from ..config import get_settings
from ..security import webhook_secret_ok

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.post("/webhook")
async def webhook(
    request: Request,
    background: BackgroundTasks,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict:
    if not webhook_secret_ok(x_telegram_bot_api_secret_token):
        raise HTTPException(status_code=401, detail="bad_webhook_secret")
    try:
        update = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="bad_json") from exc
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="bad_update")
    background.add_task(handle_update, update)
    return {"ok": True}


@router.get("/webhook")
def webhook_status() -> dict:
    settings = get_settings()
    return {
        "ok": True,
        "mode": settings.telegram_mode,
        "token": bool(settings.telegram_token),
        "secret": bool(settings.telegram_webhook_secret),
        "url": bool(settings.telegram_webhook_url),
    }
