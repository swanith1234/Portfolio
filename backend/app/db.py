"""Engine, schema creation and small connection helpers."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import StaticPool

from .config import get_settings
from .models import metadata

log = logging.getLogger("orbit.db")

_settings = get_settings()

if _settings.database_url.startswith("sqlite"):
    _is_memory = _settings.database_url in {"sqlite://", "sqlite:///:memory:"}
    engine: Engine = create_engine(
        _settings.database_url,
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=StaticPool if _is_memory else None,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - driver hook
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

else:
    engine = create_engine(
        _settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_recycle=300,
        connect_args={"options": "-c timezone=UTC"},
        future=True,
    )


def _enable_rls() -> None:
    """Lock down Supabase's REST API on every boot.

    `create_all()` does not create policies, and a table without RLS is
    readable through the public anon key. The backend connects as the table
    owner, which bypasses RLS, so enabling it changes nothing for the app.
    """
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.begin() as conn:
            for table in metadata.sorted_tables:
                conn.execute(text(f'ALTER TABLE "{table.name}" ENABLE ROW LEVEL SECURITY'))
    except Exception as exc:  # noqa: BLE001 - a permission problem must not stop boot
        log.warning("could not enable row level security: %s", exc)


def init_db(retries: int = 5) -> None:
    """Create anything missing. Safe to call on every boot."""
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            metadata.create_all(engine)
            _enable_rls()
            return
        except Exception as exc:  # a cold Postgres can refuse the first try
            last = exc
            log.warning("schema init failed (attempt %s/%s): %s", attempt, retries, exc)
            time.sleep(min(2 * attempt, 8))
    if last:
        raise last


@contextmanager
def connect() -> Iterator[Connection]:
    with engine.connect() as conn:
        yield conn


@contextmanager
def begin() -> Iterator[Connection]:
    with engine.begin() as conn:
        yield conn


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    dt = as_utc(value)
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def dispose() -> None:
    engine.dispose()
