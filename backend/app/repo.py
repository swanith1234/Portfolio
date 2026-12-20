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
    visitor_events,
    visitors,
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


# ---------------------------------------------------------------- visitor analytics


def _clean_opt(value: str | None, limit: int = 80) -> str | None:
    text = (value or "").strip()
    return text[:limit] if text else None


def upsert_visitor(
    *,
    visitor_id: str,
    source_id: int | None = None,
    name: str | None = None,
    organization: str | None = None,
    device: dict | None = None,
    geo: dict | None = None,
    ip_hash: str | None = None,
) -> None:
    """Create or refresh a visitor profile keyed by `visitor_id`."""
    if not visitor_id:
        return
    now = utcnow()
    dtype = _clean_opt((device or {}).get("device_type"), 20)
    os_name = _clean_opt((device or {}).get("os"), 40)
    browser = _clean_opt((device or {}).get("browser"), 40)
    city = _clean_opt((geo or {}).get("city"), 80)
    country = _clean_opt((geo or {}).get("country"), 40)
    clean_name = _clean_opt(name, 80)
    clean_org = _clean_opt(organization, 80)
    clean_ip = _clean_opt(ip_hash, 64)

    with begin() as conn:
        row = conn.execute(select(visitors).where(visitors.c.visitor_id == visitor_id)).first()
        if row is None:
            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(visitors).values(
                            visitor_id=visitor_id,
                            first_source_id=source_id,
                            name=clean_name,
                            organization=clean_org,
                            device_type=dtype,
                            os=os_name,
                            browser=browser,
                            city=city,
                            country=country,
                            ip_hash=clean_ip,
                            chat_messages=0,
                            resume_downloads=0,
                            first_seen_at=now,
                            last_seen_at=now,
                        )
                    )
                return
            except IntegrityError:
                pass
        updates: dict[str, Any] = {"last_seen_at": now}
        if clean_name:
            updates["name"] = clean_name
        if clean_org:
            updates["organization"] = clean_org
        if dtype and dtype != "unknown":
            updates["device_type"] = dtype
        if os_name and os_name != "Other":
            updates["os"] = os_name
        if browser and browser != "Other":
            updates["browser"] = browser
        if city:
            updates["city"] = city
        if country:
            updates["country"] = country
        if clean_ip:
            updates["ip_hash"] = clean_ip
        conn.execute(update(visitors).where(visitors.c.visitor_id == visitor_id).values(**updates))


def record_action(
    *,
    visitor_id: str,
    source_id: int,
    action: str,
    session_id: str | None = None,
    name: str | None = None,
    organization: str | None = None,
    detail: str | None = None,
    device: dict | None = None,
    geo: dict | None = None,
    ip_hash: str | None = None,
) -> None:
    """Record one main visitor action: chat_start, chat_message, or resume_download."""
    if not visitor_id or action not in {"chat_start", "chat_message", "resume_download"}:
        return
    now = utcnow()
    upsert_visitor(
        visitor_id=visitor_id,
        source_id=source_id,
        name=name,
        organization=organization,
        device=device,
        geo=geo,
        ip_hash=ip_hash,
    )
    dtype = _clean_opt((device or {}).get("device_type"), 20)
    os_name = _clean_opt((device or {}).get("os"), 40)
    browser = _clean_opt((device or {}).get("browser"), 40)
    city = _clean_opt((geo or {}).get("city"), 80)
    country = _clean_opt((geo or {}).get("country"), 40)
    clean_detail = _clean_opt(detail, 140)

    with begin() as conn:
        if action == "chat_start":
            conn.execute(
                update(visitors)
                .where(visitors.c.visitor_id == visitor_id)
                .values(chat_started_at=now, last_seen_at=now)
            )
        elif action == "chat_message":
            conn.execute(
                update(visitors)
                .where(visitors.c.visitor_id == visitor_id)
                .values(chat_messages=visitors.c.chat_messages + 1, last_seen_at=now)
            )
        elif action == "resume_download":
            conn.execute(
                update(visitors)
                .where(visitors.c.visitor_id == visitor_id)
                .values(
                    resume_downloaded_at=now,
                    resume_downloads=visitors.c.resume_downloads + 1,
                    last_seen_at=now,
                )
            )
        conn.execute(
            insert(visitor_events).values(
                visitor_id=visitor_id,
                source_id=source_id,
                session_id=session_id,
                action=action,
                detail=clean_detail,
                device_type=dtype,
                os=os_name,
                browser=browser,
                city=city,
                country=country,
                created_at=now,
            )
        )


def _source_map(conn) -> dict[int, dict]:
    rows = conn.execute(select(sources)).all()
    return {int(r._mapping["id"]): _source(r) for r in rows}


def _cutoff(days: int | None):
    if days is None or days <= 0:
        return None
    if days == 1:
        # "Today" = last 24h in UTC rolling window (works identically everywhere)
        return utcnow() - timedelta(hours=24)
    return utcnow() - timedelta(days=days)


def _resolve_source_id(conn, source_slug: str | None) -> int | None:
    if not source_slug:
        return None
    row = conn.execute(select(sources.c.id).where(sources.c.slug == slugify(source_slug))).first()
    return int(row[0]) if row else -1


def _event_filters(
    *,
    days: int | None = None,
    source_id: int | None = None,
    device_type: str | None = None,
    action: str | None = None,
) -> list[Any]:
    conds: list[Any] = []
    cutoff = _cutoff(days)
    if cutoff is not None:
        conds.append(visitor_events.c.created_at >= cutoff)
    if source_id is not None:
        conds.append(visitor_events.c.source_id == source_id)
    if device_type and device_type in {"mobile", "desktop", "tablet"}:
        conds.append(visitor_events.c.device_type == device_type)
    if action == "resume":
        conds.append(visitor_events.c.action == "resume_download")
    elif action == "chat":
        conds.append(visitor_events.c.action.in_(["chat_start", "chat_message"]))
    return conds


def _top_counts(counter: dict[str, int], limit: int = 5) -> list[dict]:
    items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [{"label": k, "count": v} for k, v in items]


def analytics_summary(
    *,
    days: int | None = None,
    source_slug: str | None = None,
    device_type: str | None = None,
    action: str | None = None,
) -> dict:
    """Aggregated analytics across tracked visitor actions with filters."""
    with connect() as conn:
        smap = _source_map(conn)
        source_id = _resolve_source_id(conn, source_slug)
        conds = _event_filters(days=days, source_id=source_id, device_type=device_type, action=action)
        stmt = select(visitor_events)
        if conds:
            stmt = stmt.where(and_(*conds))
        rows = conn.execute(stmt).all()

    all_visitors: set[str] = set()
    chatters: set[str] = set()
    downloaders: set[str] = set()
    resume_downloads = 0
    chat_starts = 0
    chat_messages = 0

    by_source_visitors: dict[str, set[str]] = {}
    by_source_resumes: dict[str, int] = {}
    by_device_visitors: dict[str, set[str]] = {}
    by_os_visitors: dict[str, set[str]] = {}
    by_browser_visitors: dict[str, set[str]] = {}
    by_place_visitors: dict[str, set[str]] = {}

    for row in rows:
        m = row._mapping
        vid = str(m["visitor_id"])
        act = str(m["action"])
        all_visitors.add(vid)

        src = smap.get(int(m["source_id"]), {})
        src_label = src.get("label") or src.get("slug") or "direct"
        by_source_visitors.setdefault(src_label, set()).add(vid)

        if act == "resume_download":
            resume_downloads += 1
            downloaders.add(vid)
            by_source_resumes[src_label] = by_source_resumes.get(src_label, 0) + 1
        elif act == "chat_start":
            chat_starts += 1
            chatters.add(vid)
        elif act == "chat_message":
            chat_messages += 1
            chatters.add(vid)

        dtype = (m["device_type"] or "unknown").capitalize()
        by_device_visitors.setdefault(dtype, set()).add(vid)
        os_name = m["os"] or "Other"
        by_os_visitors.setdefault(os_name, set()).add(vid)
        br = m["browser"] or "Other"
        by_browser_visitors.setdefault(br, set()).add(vid)
        place = ", ".join(x for x in [m["city"], m["country"]] if x) or "Unknown"
        by_place_visitors.setdefault(place, set()).add(vid)

    source_rows = sorted(
        (
            {
                "label": label,
                "visitors": len(vids),
                "resumes": by_source_resumes.get(label, 0),
            }
            for label, vids in by_source_visitors.items()
        ),
        key=lambda item: (-item["visitors"], -item["resumes"], item["label"]),
    )[:6]

    return {
        "uniqueVisitors": len(all_visitors),
        "resumeDownloads": resume_downloads,
        "resumeDownloaders": len(downloaders),
        "chatStarts": chat_starts,
        "chatters": len(chatters),
        "chatMessages": chat_messages,
        "bothCount": len(chatters & downloaders),
        "bySource": source_rows,
        "byDevice": _top_counts({k: len(v) for k, v in by_device_visitors.items()}, limit=4),
        "byOs": _top_counts({k: len(v) for k, v in by_os_visitors.items()}, limit=5),
        "byBrowser": _top_counts({k: len(v) for k, v in by_browser_visitors.items()}, limit=5),
        "byLocation": _top_counts({k: len(v) for k, v in by_place_visitors.items()}, limit=5),
    }


def recent_visitors(
    *,
    limit: int = 8,
    page: int = 0,
    action: str = "all",
    days: int | None = None,
    source_slug: str | None = None,
    device_type: str | None = None,
) -> tuple[list[dict], int]:
    """Paginated unique visitors matching filters, newest activity first."""
    with connect() as conn:
        smap = _source_map(conn)
        source_id = _resolve_source_id(conn, source_slug)
        conds = _event_filters(days=days, source_id=source_id, device_type=device_type, action=action)
        stmt = select(visitor_events).order_by(visitor_events.c.created_at.desc())
        if conds:
            stmt = stmt.where(and_(*conds))
        ev_rows = conn.execute(stmt).all()

        # Preserve newest-first ordering per visitor with filtered action counts
        seen_order: list[str] = []
        agg: dict[str, dict] = {}
        for row in ev_rows:
            m = row._mapping
            vid = str(m["visitor_id"])
            if vid not in agg:
                seen_order.append(vid)
                src = smap.get(int(m["source_id"]), {})
                agg[vid] = {
                    "lastAt": iso(m["created_at"]),
                    "source": src.get("label") or src.get("slug") or "direct",
                    "sourceSlug": src.get("slug") or "direct",
                    "device_type": m["device_type"],
                    "os": m["os"],
                    "browser": m["browser"],
                    "city": m["city"],
                    "country": m["country"],
                    "chatMessages": 0,
                    "chatStarted": False,
                    "resumeDownloads": 0,
                }
            entry = agg[vid]
            if m["action"] == "chat_message":
                entry["chatMessages"] += 1
            elif m["action"] == "chat_start":
                entry["chatStarted"] = True
            elif m["action"] == "resume_download":
                entry["resumeDownloads"] += 1

        total = len(seen_order)
        start = max(0, page) * limit
        page_ids = seen_order[start : start + limit]
        if not page_ids:
            return [], total

        vrows = conn.execute(select(visitors).where(visitors.c.visitor_id.in_(page_ids))).all()
        vmap = {str(r._mapping["visitor_id"]): r._mapping for r in vrows}

    out: list[dict] = []
    for vid in page_ids:
        vm = vmap.get(vid) or {}
        entry = agg[vid]
        out.append(
            {
                "visitorId": vid,
                "name": vm.get("name"),
                "organization": vm.get("organization"),
                "device_type": vm.get("device_type") or entry["device_type"],
                "os": vm.get("os") or entry["os"],
                "browser": vm.get("browser") or entry["browser"],
                "city": vm.get("city") or entry["city"],
                "country": vm.get("country") or entry["country"],
                "source": entry["source"],
                "sourceSlug": entry["sourceSlug"],
                "chatStarted": entry["chatStarted"] or bool(vm.get("chat_started_at")),
                "chatMessages": entry["chatMessages"],
                "resumeDownloads": entry["resumeDownloads"],
                "lastAt": entry["lastAt"],
            }
        )
    return out, total


def recent_downloads(
    *,
    limit: int = 8,
    page: int = 0,
    days: int | None = None,
    source_slug: str | None = None,
    device_type: str | None = None,
) -> tuple[list[dict], int]:
    """Paginated log of every resume download, enriched with visitor info."""
    with connect() as conn:
        smap = _source_map(conn)
        source_id = _resolve_source_id(conn, source_slug)
        conds = _event_filters(
            days=days, source_id=source_id, device_type=device_type, action="resume"
        )
        stmt = (
            select(visitor_events)
            .where(and_(*conds))
            .order_by(visitor_events.c.created_at.desc())
        )
        all_rows = conn.execute(stmt).all()
        total = len(all_rows)
        start = max(0, page) * limit
        chunk = all_rows[start : start + limit]
        if not chunk:
            return [], total

        vids = list({str(r._mapping["visitor_id"]) for r in chunk})
        vrows = conn.execute(select(visitors).where(visitors.c.visitor_id.in_(vids))).all()
        vmap = {str(r._mapping["visitor_id"]): r._mapping for r in vrows}

    out: list[dict] = []
    for row in chunk:
        m = row._mapping
        vid = str(m["visitor_id"])
        vm = vmap.get(vid) or {}
        src = smap.get(int(m["source_id"]), {})
        out.append(
            {
                "id": int(m["id"]),
                "visitorId": vid,
                "name": vm.get("name"),
                "organization": vm.get("organization"),
                "source": src.get("label") or src.get("slug") or "direct",
                "sourceSlug": src.get("slug") or "direct",
                "device_type": m["device_type"] or vm.get("device_type"),
                "os": m["os"] or vm.get("os"),
                "browser": m["browser"] or vm.get("browser"),
                "city": m["city"] or vm.get("city"),
                "country": m["country"] or vm.get("country"),
                "totalDownloads": int(vm.get("resume_downloads") or 1),
                "at": iso(m["created_at"]),
            }
        )
    return out, total
