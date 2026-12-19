"""All database access. Routers and the bot never write SQL themselves."""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from .db import begin, connect, iso, utcnow
from .models import (
    app_settings,
    chat_replies,
    chat_sessions,
    chat_turns,
    sources,
    telegram_links,
)

# ---------------------------------------------------------------- helpers


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return slug[:40] or "direct"


def _m(row: Any) -> Any:
    return row._mapping if hasattr(row, "_mapping") else row


def _source(row: Any) -> dict:
    m = _m(row)
    return {
        "id": m["id"],
        "slug": m["slug"],
        "label": m["label"] or m["slug"],
        "muted": bool(m["muted"]),
        "created_at": iso(m["created_at"]),
    }


def _session(row: Any) -> dict:
    m = _m(row)
    return {
        "id": m["id"],
        "visitor_id": m["visitor_id"],
        "source_id": m["source_id"],
        "stage": m["stage"],
        "name": m["name"],
        "organization": m["organization"],
        "exchange_count": int(m["exchange_count"] or 0),
        "ai_enabled": bool(m["ai_enabled"]),
        "created_at": iso(m["created_at"]),
        "updated_at": iso(m["updated_at"]),
    }


def _turn(row: Any) -> dict:
    m = _m(row)
    return {
        "id": m["id"],
        "session_id": m["session_id"],
        "text": m["text"],
        "exchange": int(m["exchange"] or 0),
        "at": iso(m["created_at"]),
    }


def _reply(row: Any) -> dict:
    m = _m(row)
    return {
        "id": m["id"],
        "turnId": m["turn_id"],
        "role": m["role"],
        "author": m["author"],
        "text": m["text"],
        "at": iso(m["created_at"]),
    }


# ---------------------------------------------------------------- sources


def ensure_source(slug: str, label: str | None = None, created_by: str | None = None) -> dict:
    slug = slugify(slug)
    now = utcnow()
    with begin() as conn:
        row = conn.execute(select(sources).where(sources.c.slug == slug)).first()
        if row is None:
            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(sources).values(
                            slug=slug,
                            label=(label or slug.replace("-", " ").title())[:80],
                            muted=False,
                            created_by=created_by,
                            created_at=now,
                        )
                    )
            except IntegrityError:
                pass
            row = conn.execute(select(sources).where(sources.c.slug == slug)).first()
        elif label and not row._mapping["label"]:
            conn.execute(update(sources).where(sources.c.id == row._mapping["id"]).values(label=label[:80]))
            row = conn.execute(select(sources).where(sources.c.id == row._mapping["id"])).first()
    return _source(row)


def set_source_label(slug: str, label: str | None) -> dict | None:
    """Rename a source. `None` means "leave the label alone"."""
    if not label:
        return get_source(slug)
    with begin() as conn:
        row = conn.execute(select(sources).where(sources.c.slug == slugify(slug))).first()
        if row is None:
            return None
        conn.execute(
            update(sources).where(sources.c.id == row._mapping["id"]).values(label=label[:80])
        )
        row = conn.execute(select(sources).where(sources.c.id == row._mapping["id"])).first()
    return _source(row)


def get_source(slug: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(select(sources).where(sources.c.slug == slugify(slug))).first()
    return _source(row) if row else None


def get_source_by_id(source_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(select(sources).where(sources.c.id == source_id)).first()
    return _source(row) if row else None


def list_sources() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(select(sources).order_by(sources.c.id.asc())).all()
    return [_source(r) for r in rows]


def set_source_muted(slug: str, muted: bool) -> dict | None:
    with begin() as conn:
        conn.execute(update(sources).where(sources.c.slug == slugify(slug)).values(muted=muted))
        row = conn.execute(select(sources).where(sources.c.slug == slugify(slug))).first()
    return _source(row) if row else None


# ---------------------------------------------------------------- settings


def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as conn:
        row = conn.execute(select(app_settings.c.value).where(app_settings.c.key == key)).first()
    return row[0] if row else default


def set_setting(key: str, value: str) -> None:
    with begin() as conn:
        existing = conn.execute(select(app_settings.c.key).where(app_settings.c.key == key)).first()
        if existing:
            conn.execute(update(app_settings).where(app_settings.c.key == key).values(value=value))
        else:
            conn.execute(insert(app_settings).values(key=key, value=value))


def delete_setting(key: str) -> None:
    with begin() as conn:
        conn.execute(delete(app_settings).where(app_settings.c.key == key))


# ---------------------------------------------------------------- blocked visitors


def _block_key(visitor_id: str) -> str:
    return f"blocked:{visitor_id}"


def is_blocked(visitor_id: str) -> bool:
    return get_setting(_block_key(visitor_id)) == "1"


def set_blocked(visitor_id: str, blocked: bool) -> None:
    if blocked:
        set_setting(_block_key(visitor_id), "1")
    else:
        delete_setting(_block_key(visitor_id))


# ---------------------------------------------------------------- chat sessions


def create_session(*, visitor_id: str, source_id: int) -> dict:
    now = utcnow()
    session_id = str(uuid.uuid4())
    with begin() as conn:
        conn.execute(
            insert(chat_sessions).values(
                id=session_id,
                visitor_id=visitor_id,
                source_id=source_id,
                stage="name",
                exchange_count=0,
                ai_enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        row = conn.execute(select(chat_sessions).where(chat_sessions.c.id == session_id)).first()
    return _session(row)


def latest_session(visitor_id: str, source_id: int, within_hours: int) -> dict | None:
    cutoff = utcnow() - timedelta(hours=max(1, within_hours))
    with connect() as conn:
        row = conn.execute(
            select(chat_sessions)
            .where(
                and_(
                    chat_sessions.c.visitor_id == visitor_id,
                    chat_sessions.c.source_id == source_id,
                    chat_sessions.c.updated_at >= cutoff,
                )
            )
            .order_by(chat_sessions.c.updated_at.desc())
            .limit(1)
        ).first()
    return _session(row) if row else None


def get_session(session_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(select(chat_sessions).where(chat_sessions.c.id == session_id)).first()
    return _session(row) if row else None


def update_session(session_id: str, **fields: Any) -> dict | None:
    allowed = {"stage", "name", "organization", "exchange_count", "ai_enabled"}
    values = {k: v for k, v in fields.items() if k in allowed}
    values["updated_at"] = utcnow()
    with begin() as conn:
        conn.execute(update(chat_sessions).where(chat_sessions.c.id == session_id).values(**values))
        row = conn.execute(select(chat_sessions).where(chat_sessions.c.id == session_id)).first()
    return _session(row) if row else None


def bump_exchange(session_id: str) -> int:
    with begin() as conn:
        conn.execute(
            update(chat_sessions)
            .where(chat_sessions.c.id == session_id)
            .values(exchange_count=chat_sessions.c.exchange_count + 1, updated_at=utcnow())
        )
        row = conn.execute(select(chat_sessions.c.exchange_count).where(chat_sessions.c.id == session_id)).first()
    return int(row._mapping["exchange_count"]) if row else 0


# ---------------------------------------------------------------- turns & replies


def add_turn(session_id: str, text: str, exchange: int) -> dict:
    now = utcnow()
    with begin() as conn:
        result = conn.execute(
            insert(chat_turns).values(
                session_id=session_id,
                text=text,
                exchange=exchange,
                created_at=now,
            )
        )
        turn_id = int(result.inserted_primary_key[0])
        conn.execute(update(chat_sessions).where(chat_sessions.c.id == session_id).values(updated_at=now))
        row = conn.execute(select(chat_turns).where(chat_turns.c.id == turn_id)).first()
    return _turn(row)


def get_turn(turn_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(select(chat_turns).where(chat_turns.c.id == turn_id)).first()
    return _turn(row) if row else None


def reply_to_turn(session_id: str, turn_id: int, text: str, author: str) -> dict | None:
    """Claim the one reply slot for a turn.

    The unique constraint on chat_replies.turn_id is the referee. If the slot
    is taken we return None and the caller discards its answer.
    """
    now = utcnow()
    role = "owner" if author == "owner" else "ai"
    with begin() as conn:
        turn = conn.execute(
            select(chat_turns.c.id, chat_turns.c.session_id).where(chat_turns.c.id == turn_id)
        ).first()
        if not turn or turn._mapping["session_id"] != session_id:
            return None
        try:
            with conn.begin_nested():
                result = conn.execute(
                    insert(chat_replies).values(
                        session_id=session_id,
                        turn_id=turn_id,
                        role=role,
                        author=author,
                        text=text,
                        created_at=now,
                    )
                )
        except IntegrityError:
            return None
        reply_id = int(result.inserted_primary_key[0])
        conn.execute(update(chat_sessions).where(chat_sessions.c.id == session_id).values(updated_at=now))
        row = conn.execute(select(chat_replies).where(chat_replies.c.id == reply_id)).first()
    return _reply(row)


def turn_answered(turn_id: int) -> bool:
    with connect() as conn:
        row = conn.execute(select(chat_replies.c.id).where(chat_replies.c.turn_id == turn_id)).first()
    return row is not None


def replies_after(session_id: str, after_id: int = 0, limit: int = 200) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            select(chat_replies)
            .where(and_(chat_replies.c.session_id == session_id, chat_replies.c.id > after_id))
            .order_by(chat_replies.c.id.asc())
            .limit(limit)
        ).all()
    return [_reply(r) for r in rows]


def session_history(
    session_id: str,
    before_turn_id: int | None = None,
    limit: int = 12,
) -> list[dict]:
    """Visitor questions paired with the answers they were actually given.

    Built from the minimal turn/reply rows so the model gets real conversation
    context without the server storing the visible transcript.
    """
    stmt = (
        select(
            chat_turns.c.id.label("turn_id"),
            chat_turns.c.text.label("question"),
            chat_replies.c.text.label("answer"),
            chat_replies.c.role.label("answer_role"),
        )
        .select_from(chat_turns.outerjoin(chat_replies, chat_replies.c.turn_id == chat_turns.c.id))
        .where(chat_turns.c.session_id == session_id)
    )
    if before_turn_id is not None:
        stmt = stmt.where(chat_turns.c.id < before_turn_id)
    stmt = stmt.order_by(chat_turns.c.id.desc()).limit(max(1, limit))
    with connect() as conn:
        rows = conn.execute(stmt).all()
    out: list[dict] = []
    for row in reversed(rows):
        m = row._mapping
        out.append({"role": "visitor", "text": m["question"]})
        if m["answer"]:
            out.append({"role": m["answer_role"] or "ai", "text": m["answer"]})
    return out


# ---------------------------------------------------------------- telegram links


def link_message(
    *,
    chat_id: int,
    message_id: int,
    session_id: str,
    turn_id: int,
) -> None:
    try:
        with begin() as conn:
            with conn.begin_nested():
                conn.execute(
                    insert(telegram_links).values(
                        chat_id=chat_id,
                        message_id=message_id,
                        session_id=session_id,
                        turn_id=turn_id,
                        created_at=utcnow(),
                    )
                )
    except IntegrityError:
        pass


def lookup_link(chat_id: int, message_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            select(telegram_links).where(
                and_(telegram_links.c.chat_id == chat_id, telegram_links.c.message_id == message_id)
            )
        ).first()
    if not row:
        return None
    m = row._mapping
    return {
        "session_id": m["session_id"],
        "turn_id": m["turn_id"],
    }
