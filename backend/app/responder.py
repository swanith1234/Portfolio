"""The chat engine: session shape, forwarding, and the first-wins answer path."""

from __future__ import annotations

import logging

from . import llm, repo, telegram
from .analytics import render_chat_forward
from .config import get_settings, telegram_deep_link

log = logging.getLogger("orbit.responder")


def ai_globally_on() -> bool:
    return (repo.get_setting("ai_global", "on") or "on") != "off"


def session_payload(session: dict, source_slug: str) -> dict:
    settings = get_settings()
    cap = settings.chat_max_exchanges
    count = int(session["exchange_count"])
    remaining = max(0, cap - count)
    in_chat = session["stage"] == "chat"
    return {
        "id": session["id"],
        "stage": session["stage"],
        "name": session["name"],
        "organization": session["organization"],
        "exchangeCount": count,
        "remaining": remaining,
        "maxExchanges": cap,
        # Kept for the widget contract: a session is never hard-closed now.
        # Past the cap it stays open and keeps forwarding to Telegram.
        "closed": False,
        "overLimit": in_chat and remaining == 0,
        "aiEnabled": bool(session["ai_enabled"]) and ai_globally_on(),
        "telegram": telegram_deep_link(f"ref_{source_slug}"),
    }


def forward_to_telegram(
    *,
    session: dict,
    text: str,
    source: dict,
    exchange: int,
    over_limit: bool,
    turn_id: int | None = None,
    device: dict | None = None,
) -> None:
    """Every visitor message reaches Telegram, with or without an AI answer."""
    settings = get_settings()
    if not settings.telegram_on:
        return

    body = render_chat_forward(
        session=session,
        text=text,
        source=source,
        exchange=exchange,
        cap=settings.chat_max_exchanges,
        over_limit=over_limit,
        device=device,
    )

    keyboard = None
    if turn_id:
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "I'll answer", "callback_data": f"t:hold:{turn_id}"},
                    {"text": "Let AI answer", "callback_data": f"t:ai:{turn_id}"},
                ]
            ]
        }

    for owner in settings.telegram_owner_ids:
        message_id = telegram.send_message(owner, body, keyboard)
        if message_id and turn_id:
            repo.link_message(
                chat_id=owner,
                message_id=message_id,
                session_id=session["id"],
                turn_id=turn_id,
            )


def ai_answer(
    session_id: str,
    turn_id: int,
    question: str,
    history: list[dict] | None = None,
) -> None:
    """Background job. Loses the race gracefully if the owner got there first."""
    session = repo.get_session(session_id)
    if not session or not session["ai_enabled"] or not ai_globally_on():
        return
    if repo.turn_answered(turn_id):
        return

    # Real conversation context: the transcript the browser sent, or (when
    # the AI is triggered from Telegram, where no browser is involved) the
    # visitor questions paired with the answers they were actually given.
    # System/UI copy is dropped by llm._history_messages.
    if history is None:
        history = repo.session_history(session_id, before_turn_id=turn_id, limit=12)
    text, source = llm.answer(question, history)
    if not text:
        return
    if repo.turn_answered(turn_id):
        log.info("turn %s already answered; discarding %s answer", turn_id, source)
        return
    # author records which engine actually answered: the model ("llm") or the
    # deterministic fallback ("kb").
    repo.reply_to_turn(session_id, turn_id, text, source)


def owner_answer(session_id: str, turn_id: int, text: str) -> bool:
    return repo.reply_to_turn(session_id, turn_id, text, "owner") is not None
