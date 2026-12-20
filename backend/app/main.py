"""App factory, lifecycle, CORS and error shape."""

from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import repo, telegram as tg
from .bot import handle_update
from .config import get_settings, set_bot_username, warnings
from .db import dispose, init_db
from .routers import admin, chat, resume, telegram

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
# httpx logs every request URL at INFO, and the Telegram Bot API puts the bot
# token in the path. Nothing that touches a secret is allowed to be logged.
for noisy in ("httpx", "httpcore"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("orbit")

settings = get_settings()
STARTED_AT = time.time()
_STOP = threading.Event()


def _poll_forever() -> None:
    """Development fallback when there is no public URL to point Telegram at."""
    offset = 0
    while not _STOP.is_set():
        updates = tg.get_updates(offset)
        if not updates:
            continue
        for update in updates:
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            try:
                handle_update(update)
            except Exception as exc:  # noqa: BLE001 - one bad update must not stop the loop
                log.exception("polled update failed: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()

    if settings.telegram_on:
        tg.set_profile()
        tg.set_commands()
        me = tg.get_me()
        if me and me.get("username"):
            set_bot_username(me["username"])

        if settings.telegram_mode == "webhook":
            # Render's URL is enough; TELEGRAM_WEBHOOK_URL only overrides it.
            hook = settings.telegram_webhook_url or (
                f"{settings.api_base_url}/api/telegram/webhook" if settings.api_base_url else ""
            )
            if hook:
                ok = tg.set_webhook(hook, settings.telegram_webhook_secret)
                log.info("telegram webhook %s (%s)", "registered" if ok else "FAILED", hook)
            else:
                log.warning("no webhook URL — set API_BASE_URL or TELEGRAM_WEBHOOK_URL")
        else:
            # Laptop mode: pull updates ourselves, no public URL needed.
            tg.delete_webhook()
            threading.Thread(target=_poll_forever, name="telegram-poll", daemon=True).start()
            log.info("telegram polling started")
    else:
        log.info("telegram off — commands and notifications are disabled")

    log.info("store: %s", "postgres" if settings.supabase_on else "sqlite")
    providers = [
        p
        for p, on in (
            ("gemini", settings.gemini_on),
            ("groq", settings.groq_on),
            ("openrouter", settings.openrouter_on),
        )
        if on
    ]
    log.info("llm: %s", "+".join(providers) if providers else "off (knowledge base answers)")
    for warning in warnings():
        log.warning("%s", warning)

    yield

    _STOP.set()
    dispose()


app = FastAPI(
    title="Zefi API",
    version="2.0.0",
    description="Resume-grounded chat, resume-download alerts and the Telegram-operated bot.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.allowed_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["content-type", "x-admin-key"],
    max_age=600,
)

app.include_router(resume.router)
app.include_router(chat.router)
app.include_router(telegram.router)
app.include_router(admin.router)


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": exc.detail},
        status_code=exc.status_code,
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def unhandled_error(_request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled: %s", exc)
    return JSONResponse({"ok": False, "error": "server_error"}, status_code=500)


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "uptime": int(time.time() - STARTED_AT),
        "store": "postgres" if settings.supabase_on else "sqlite",
        "telegram": settings.telegram_on,
        "gemini": settings.gemini_on,
        "groq": settings.groq_on,
        "openrouter": settings.openrouter_on,
        "llm": settings.llm_on,
        "ai": repo.get_setting("ai_global", "on") or "on",
        "warnings": warnings(),
    }


@app.get("/api")
def api_info() -> dict:
    return {
        "ok": True,
        "service": "swanith-orbit-api",
        "docs": "/docs",
        "health": "/api/health",
    }


# ---------------------------------------------------------------- dev site
# Vercel serves the portfolio in production and proxies /api/* here. In local
# development nothing proxies, so this process also serves the page itself:
# http://localhost:8000/ and http://localhost:8000/visit/<slug> then behave
# exactly like the deployed site. Never mounted in production.
SITE_DIR = Path(__file__).resolve().parents[2] / "frontend"

if not settings.is_prod and (SITE_DIR / "index.html").exists():

    @app.get("/visit/{slug}", include_in_schema=False)
    def campaign_page(slug: str) -> FileResponse:  # noqa: ARG001 - the page routes itself
        return FileResponse(SITE_DIR / "index.html")

    @app.get("/", include_in_schema=False)
    def landing() -> FileResponse:
        return FileResponse(SITE_DIR / "index.html")

    app.mount("/", StaticFiles(directory=SITE_DIR, html=True), name="site")

else:

    @app.get("/")
    def root() -> dict:
        return api_info()
