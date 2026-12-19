"""Configuration.

Everything comes from the environment. Nothing is hard-coded, and every
value has a safe default so the service boots with an empty .env.

`backend/.env` is read at import time if it exists. Real environment
variables always win, which is what Render and Vercel rely on.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

try:  # optional: the app still runs if python-dotenv is missing
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except Exception:  # noqa: BLE001 - a broken .env must not stop the service
    pass


def _str(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _int(key: str, default: int) -> int:
    try:
        return int(_str(key, str(default)))
    except ValueError:
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(_str(key, str(default)))
    except ValueError:
        return default


def _csv(key: str) -> tuple[str, ...]:
    raw = _str(key).replace("\n", ",")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _id_set(key: str) -> frozenset[int]:
    out: set[int] = set()
    for part in _str(key).replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return frozenset(out)


def _origins() -> tuple[str, ...]:
    raw = _str("ALLOWED_ORIGINS", "*")
    if raw == "*":
        return ("*",)
    return tuple(o.strip().rstrip("/") for o in raw.split(",") if o.strip())


def _models() -> tuple[str, ...]:
    """Ordered fallback chain for OpenRouter.

    OPENROUTER_MODEL is the primary; OPENROUTER_MODELS adds backups. Free
    models are rate-limited per upstream provider, so one model is not enough.
    """
    chain = _csv("OPENROUTER_MODEL") + _csv("OPENROUTER_MODELS")
    if not chain:
        chain = (
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3.5-super-vl:free",
            "~recursive/flint-latest:free",
            "google/gemma-4-31b-it:free",
        )
    out: list[str] = []
    for model in chain:
        if model not in out:
            out.append(model)
    return tuple(out)


def _database_url() -> str:
    raw = _str("DATABASE_URL") or _str("SUPABASE_DB_URL")
    if not raw:
        return f"sqlite:///{BASE_DIR / 'orbit.db'}"
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://") :]
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://") :]
    return raw


def _visit_secret() -> str:
    raw = _str("VISIT_SECRET")
    if raw:
        return raw
    # A dev convenience only: production sets VISIT_SECRET explicitly so the
    # value survives restarts and multiple instances.
    path = BASE_DIR / ".orbit-secret"
    try:
        if path.exists():
            saved = path.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        generated = secrets.token_hex(32)
        path.write_text(generated, encoding="utf-8")
        path.chmod(0o600)
        return generated
    except OSError:
        return secrets.token_hex(32)


@dataclass(frozen=True)
class Settings:
    env: str
    port: int
    public_url: str
    api_base_url: str
    allowed_origins: tuple[str, ...]

    database_url: str
    visit_secret: str
    admin_api_key: str

    telegram_token: str
    telegram_owner_ids: frozenset[int]
    telegram_mode: str
    telegram_webhook_url: str
    telegram_webhook_secret: str
    telegram_bot_username: str

    openrouter_key: str
    openrouter_models: tuple[str, ...]
    openrouter_timeout_ms: int
    openrouter_budget_ms: int
    openrouter_eval_timeout_ms: int
    openrouter_eval_budget_ms: int

    chat_max_exchanges: int
    chat_max_chars: int
    chat_rate_per_min: int
    chat_session_reuse_hours: int

    owner_tz: str

    @property
    def is_prod(self) -> bool:
        return self.env.lower() in {"production", "prod"}

    @property
    def telegram_on(self) -> bool:
        return bool(self.telegram_token and self.telegram_owner_ids)

    @property
    def openrouter_on(self) -> bool:
        return bool(self.openrouter_key)

    @property
    def supabase_on(self) -> bool:
        return self.database_url.startswith("postgresql")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        env=_str("ENV", "development"),
        port=_int("PORT", 8000),
        public_url=_str("PUBLIC_URL", "http://localhost:3000").rstrip("/"),
        api_base_url=_str("API_BASE_URL", "http://localhost:8000").rstrip("/"),
        allowed_origins=_origins(),
        database_url=_database_url(),
        visit_secret=_visit_secret(),
        admin_api_key=_str("ADMIN_API_KEY"),
        telegram_token=_str("TELEGRAM_BOT_TOKEN"),
        telegram_owner_ids=_id_set("TELEGRAM_OWNER_ID"),
        telegram_mode=_str("TELEGRAM_MODE", "webhook").lower(),
        telegram_webhook_url=_str("TELEGRAM_WEBHOOK_URL"),
        telegram_webhook_secret=_str("TELEGRAM_WEBHOOK_SECRET"),
        telegram_bot_username=_str("TELEGRAM_BOT_USERNAME"),
        openrouter_key=_str("OPENROUTER_API_KEY"),
        openrouter_models=_models(),
        openrouter_timeout_ms=_int("OPENROUTER_TIMEOUT_MS", 12000),
        openrouter_budget_ms=_int("OPENROUTER_BUDGET_MS", 30000),
        openrouter_eval_timeout_ms=_int("OPENROUTER_EVAL_TIMEOUT_MS", 5000),
        openrouter_eval_budget_ms=_int("OPENROUTER_EVAL_BUDGET_MS", 9000),
        chat_max_exchanges=_int("CHAT_MAX_EXCHANGES", 10),
        chat_max_chars=_int("CHAT_MAX_CHARS", 800),
        chat_rate_per_min=_int("CHAT_RATE_PER_MIN", 12),
        chat_session_reuse_hours=_int("CHAT_SESSION_REUSE_HOURS", 6),
        owner_tz=_str("OWNER_TZ", "Asia/Kolkata"),
    )


def campaign_url(slug: str) -> str:
    """The shareable link for a source."""
    base = get_settings().public_url
    return f"{base}/visit/{slug}"


# Filled at boot from getMe() when TELEGRAM_BOT_USERNAME is blank.
_BOT_USERNAME: str | None = None


def set_bot_username(username: str) -> None:
    global _BOT_USERNAME
    _BOT_USERNAME = (username or "").lstrip("@").strip() or None


def telegram_deep_link(payload: str = "") -> str:
    """Direct link to the bot, if its username is known."""
    username = _BOT_USERNAME or get_settings().telegram_bot_username
    if not username:
        return ""
    link = f"https://t.me/{username}"
    return f"{link}?start={payload}" if payload else link


def warnings() -> list[str]:
    """Human-readable list of what is switched off. Printed at boot."""
    s = get_settings()
    out: list[str] = []
    if not s.telegram_token:
        out.append("TELEGRAM_BOT_TOKEN is empty — no notifications, no bot.")
    if not s.telegram_owner_ids:
        out.append("TELEGRAM_OWNER_ID is empty — every Telegram update is ignored.")
    if not s.openrouter_key:
        out.append("OPENROUTER_API_KEY is empty — deterministic resume answers only.")
    if not s.supabase_on:
        out.append("DATABASE_URL is not a Postgres URL — using SQLite at backend/orbit.db.")
    if not s.admin_api_key:
        out.append("ADMIN_API_KEY is empty — the admin sources API is disabled.")
    if s.is_prod and "*" in s.allowed_origins:
        out.append("ALLOWED_ORIGINS is * in production — set your Vercel domain.")
    if not s.public_url.startswith("https://") and s.is_prod:
        out.append("PUBLIC_URL is not https — campaign links will be wrong in production.")
    return out
