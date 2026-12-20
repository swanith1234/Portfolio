"""The visitor-facing chat API.

Flow: name -> organisation -> free chat (AI answers up to the cap) -> the
composer keeps working, messages keep reaching Telegram, the AI steps aside.
No redirect, ever.

The visible transcript lives in browser localStorage; this API stores only
onboarding state, turns, one reply per turn, and reply routing.
"""

from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, Field

from .. import repo
from ..config import get_settings
from ..device import parse_ua
from ..evaluate import NAME, ORGANIZATION, extract_identity
from ..responder import ai_answer, ai_globally_on, forward_to_telegram, session_payload
from ..security import RateLimiter, client_ip, geo_from_headers, hash_ip

router = APIRouter(prefix="/api/chat", tags=["chat"])

_settings = get_settings()
_limiter = RateLimiter(limit=_settings.chat_rate_per_min)

VISITOR_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class StartIn(BaseModel):
    visitorId: str = Field(min_length=8, max_length=64)
    source: str = Field(default="direct", max_length=80)


class HistoryItem(BaseModel):
    """One line of the browser transcript sent as model context."""

    role: Literal["visitor", "ai", "owner", "system"]
    text: str = Field(min_length=1, max_length=2000)


class SendIn(BaseModel):
    sessionId: str = Field(min_length=8, max_length=64)
    text: str = Field(min_length=1, max_length=2000)
    history: list[HistoryItem] | None = Field(default=None, max_length=20)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[: _settings.chat_max_chars]


def _source_for(session: dict) -> dict:
    return repo.get_source_by_id(session["source_id"]) or {"id": session["source_id"], "slug": "direct", "label": "Direct"}


def _greeting() -> str:
    return (
        "Hey — I'm Zefi, the guide on this page. I answer questions about Swanith "
        "straight from his resume, and he can jump in himself. First: who am I speaking with?"
    )


def _welcome(session: dict) -> str:
    """The first line shown when this browser has no saved transcript yet."""
    stage = session["stage"]
    if stage == "name":
        if session.get("organization"):
            return f"Got it — {session['organization']}. And what's your name?"
        return _greeting()
    if stage == "org":
        return f"Hi {session.get('name') or 'there'}! Which organisation are you with?"
    name = session.get("name") or "there"
    remaining = max(0, _settings.chat_max_exchanges - int(session["exchange_count"]))
    if remaining <= 0:
        return f"Welcome back, {name}. Every message now goes straight to Swanith — he replies in this panel."
    return (
        f"Welcome back, {name}. Ask me anything about Swanith's work — "
        f"you have {remaining} messages before the rest goes straight to him."
    )


def _session_view(session: dict) -> dict:
    source = _source_for(session)
    return session_payload(session, source["slug"])


def _system(text: str) -> list[dict]:
    return [{"role": "system", "text": text}]


@router.post("/start")
def start(body: StartIn, request: Request) -> dict:
    if not VISITOR_ID.match(body.visitorId):
        raise HTTPException(status_code=400, detail="bad_visitor_id")

    ip_hash = hash_ip(client_ip(request))
    if not _limiter.allow(f"start:{ip_hash}"):
        raise HTTPException(status_code=429, detail="rate_limited")

    source = repo.ensure_source(body.source or "direct")
    if repo.is_blocked(body.visitorId):
        return {"ok": True, "blocked": True, "session": None, "welcome": ""}

    session = repo.latest_session(body.visitorId, source["id"], _settings.chat_session_reuse_hours)
    fresh = session is None
    if fresh:
        session = repo.create_session(visitor_id=body.visitorId, source_id=source["id"])
        repo.record_action(
            visitor_id=body.visitorId,
            source_id=source["id"],
            action="chat_start",
            session_id=session["id"],
            device=parse_ua(request.headers.get("user-agent")),
            geo=geo_from_headers(dict(request.headers)),
            ip_hash=ip_hash,
        )

    return {
        "ok": True,
        "fresh": fresh,
        "resumed": not fresh,
        "session": _session_view(session),
        "welcome": _welcome(session),
    }


@router.post("/send")
def send(body: SendIn, request: Request, background: BackgroundTasks) -> dict:
    session = repo.get_session(body.sessionId)
    if not session:
        raise HTTPException(status_code=404, detail="unknown_session")

    if repo.is_blocked(session["visitor_id"]):
        raise HTTPException(status_code=403, detail="blocked")

    text = _clean(body.text)
    if not text:
        raise HTTPException(status_code=400, detail="empty_message")

    source = _source_for(session)
    stage = session["stage"]
    dev = parse_ua(request.headers.get("user-agent"))
    geo = geo_from_headers(dict(request.headers))
    ip_hash = hash_ip(client_ip(request))

    if stage in {"name", "org"}:
        # Evaluate the reply against the full onboarding state: the model
        # gets what is already known and what was asked, and returns every
        # field this reply provides (name and organisation together) as JSON.
        # Fields already known are never overwritten; nothing usable -> re-ask.
        asked = NAME.question if stage == "name" else ORGANIZATION.question
        found = extract_identity(
            text,
            name=session["name"],
            organization=session["organization"],
            asked=asked,
        )
        if not found:
            background.add_task(
                forward_to_telegram,
                session=session,
                text=text,
                source=source,
                exchange=0,
                over_limit=False,
                turn_id=None,
                device=dev,
            )
            field = NAME if stage == "name" else ORGANIZATION
            return {
                "ok": True,
                "turnId": None,
                "aiPending": False,
                "session": _session_view(session),
                "messages": _system(field.reask),
            }

        name = found.get("name") or session["name"]
        organization = found.get("organization") or session["organization"]
        next_stage = "chat" if name and organization else ("org" if name else "name")
        session = (
            repo.update_session(
                session["id"],
                name=name,
                organization=organization,
                stage=next_stage,
            )
            or session
        )
        repo.upsert_visitor(
            visitor_id=session["visitor_id"],
            source_id=source["id"],
            name=name,
            organization=organization,
            device=dev,
            geo=geo,
            ip_hash=ip_hash,
        )
        background.add_task(
            forward_to_telegram,
            session=session,
            text=text,
            source=source,
            exchange=0,
            over_limit=False,
            turn_id=None,
            device=dev,
        )
        if next_stage == "chat":
            message = (
                f"Thanks, {name}. Ask me anything about Swanith's work — "
                f"you have {_settings.chat_max_exchanges} messages before the rest goes straight to him."
            )
        elif next_stage == "org":
            message = "Which organisation are you with?"
        else:
            # The visitor gave an organisation before a name.
            message = f"Got it — {organization}. And what's your name?"
        return {
            "ok": True,
            "turnId": None,
            "aiPending": False,
            "session": _session_view(session),
            "messages": _system(message),
        }

    # ---- chat stage -------------------------------------------------------
    # Only real questions are rate limited: name and organisation are
    # single-shot, and the over-limit messages must always get through.
    if not _limiter.allow(f"msg:{session['visitor_id']}"):
        raise HTTPException(status_code=429, detail="rate_limited")

    count = repo.bump_exchange(session["id"])
    over_limit = count > _settings.chat_max_exchanges
    turn = repo.add_turn(session["id"], text, count)
    repo.record_action(
        visitor_id=session["visitor_id"],
        source_id=source["id"],
        action="chat_message",
        session_id=session["id"],
        name=session.get("name"),
        organization=session.get("organization"),
        detail=text[:120],
        device=dev,
        geo=geo,
        ip_hash=ip_hash,
    )

    background.add_task(
        forward_to_telegram,
        session=session,
        text=text,
        source=source,
        exchange=count,
        over_limit=over_limit,
        turn_id=turn["id"],
        device=dev,
    )

    messages: list[dict] = []
    ai_pending = False
    if over_limit:
        # Only the first message past the cap gets a notice; after that the
        # composer stays open and the panel shows a persistent line.
        if count == _settings.chat_max_exchanges + 1:
            messages = _system(
                "That's the last answer I'm allowed to give. I've passed this to Swanith — "
                "keep typing here and he'll reply in this panel."
            )
    elif session["ai_enabled"]:
        history = [item.model_dump() for item in body.history] if body.history else None
        background.add_task(ai_answer, session["id"], turn["id"], text, history)
        ai_pending = ai_globally_on()

    session = repo.get_session(session["id"]) or session
    return {
        "ok": True,
        "turnId": turn["id"],
        "aiPending": ai_pending,
        "session": _session_view(session),
        "messages": messages,
    }


@router.get("/poll")
def poll(sessionId: str, after: int = 0) -> dict:
    session = repo.get_session(sessionId)
    if not session:
        raise HTTPException(status_code=404, detail="unknown_session")
    return {
        "ok": True,
        "session": _session_view(session),
        "replies": repo.replies_after(session["id"], max(0, after)),
    }
