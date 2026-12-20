"""Telegram is the admin interface. This file is the whole control panel."""

from __future__ import annotations

import logging
import threading

from . import analytics, repo, telegram
from .config import campaign_url, get_settings
from .responder import ai_answer, owner_answer

log = logging.getLogger("orbit.bot")


# ---------------------------------------------------------------- helpers


def _is_owner(user_id: int | None) -> bool:
    return bool(user_id) and user_id in get_settings().telegram_owner_ids


def _command(text: str) -> tuple[str, list[str]]:
    parts = (text or "").strip().split()
    if not parts:
        return "", []
    head = parts[0].lstrip("/").split("@")[0].lower()
    return head, parts[1:]


def _send(chat_id: int, text: str, keyboard: dict | None = None) -> int | None:
    return telegram.send_message(chat_id, text, keyboard)


# ---------------------------------------------------------------- commands


def cmd_start(chat_id: int) -> None:
    _send(
        chat_id,
        "\n".join(
            [
                "<b>Zefi</b> — Swanith's admin console",
                "",
                "This chat is the console. Nothing else to log into.",
                "",
                "· /stats — summary, devices, sources &amp; filters",
                "· /downloads — who downloaded the resume",
                "· /visitors — people who chatted or downloaded",
                "· /sources — every campaign link",
                "· /addsource &lt;slug&gt; [Label] — new link in one line",
                "· /mute &lt;slug&gt; — silence resume-download notifications",
                "· /ai on|off — automatic answers",
                "",
                "<i>Every visitor message is forwarded here — tap \"I'll answer\" to stop the AI and reply directly. "
                "You also get a notification whenever someone downloads the resume.</i>",
            ]
        ),
        {
            "inline_keyboard": [
                [
                    {"text": "Stats", "callback_data": "menu:stats"},
                    {"text": "Downloads", "callback_data": "menu:downloads"},
                ],
                [
                    {"text": "Sources", "callback_data": "menu:sources"},
                    {"text": "Help", "callback_data": "menu:help"},
                ],
            ]
        },
    )


def _parse_filter_args(args: list[str]) -> tuple[int, str, str, str | None]:
    """Parse flexible Telegram args into (days, device, action, source_slug).

    days=0 means all time; 1=24h; 7=7d; 30=30d.
    """
    days = 7
    device = "all"
    action = "all"
    source: str | None = None
    for raw in args:
        tok = raw.strip().lower()
        if not tok:
            continue
        if tok in {"today", "24h", "1d", "1"}:
            days = 1
        elif tok in {"7d", "week", "7"}:
            days = 7
        elif tok in {"30d", "month", "30"}:
            days = 30
        elif tok in {"all", "alltime", "ever"}:
            days = 0
        elif tok in {"mobile", "desktop", "tablet"}:
            device = tok
        elif tok in {"resume", "resumes", "download", "downloads"}:
            action = "resume"
        elif tok in {"chat", "chatted", "messages"}:
            action = "chat"
        elif tok.startswith("source:") or tok.startswith("src:"):
            val = tok.split(":", 1)[1].strip()
            if val:
                source = repo.slugify(val)
    return days, device, action, source


def _days_arg(days: int) -> int | None:
    return None if days <= 0 else days


def _dev_arg(device: str) -> str | None:
    return None if device == "all" else device


def _stats_view(days: int = 7, device: str = "all", action: str = "all", source: str | None = None) -> tuple[str, dict]:
    summary = repo.analytics_summary(
        days=_days_arg(days),
        source_slug=source,
        device_type=_dev_arg(device),
        action=action,
    )
    text = analytics.render_stats(
        summary,
        days=_days_arg(days),
        source=source,
        device=_dev_arg(device),
        action=action,
    )
    range_row = [
        {
            "text": f"{'• ' if days == d else ''}{lbl}",
            "callback_data": f"a:st:{d}:{device}:{action}",
        }
        for lbl, d in (("24h", 1), ("7d", 7), ("30d", 30), ("All", 0))
    ]
    dev_row = [
        {
            "text": f"{'• ' if device == d else ''}{lbl}",
            "callback_data": f"a:st:{days}:{d}:{action}",
        }
        for lbl, d in (("All dev", "all"), ("Mobile", "mobile"), ("Desktop", "desktop"))
    ]
    nav_row = [
        {"text": "📄 Downloads", "callback_data": f"a:dl:{days}:{device}:0"},
        {"text": "👥 Visitors", "callback_data": f"a:vs:{days}:{device}:{action}:0"},
    ]
    return text, {"inline_keyboard": [range_row, dev_row, nav_row]}


def _downloads_view(
    days: int = 7,
    device: str = "all",
    page: int = 0,
    source: str | None = None,
    page_size: int = 6,
) -> tuple[str, dict]:
    rows, total = repo.recent_downloads(
        limit=page_size,
        page=page,
        days=_days_arg(days),
        source_slug=source,
        device_type=_dev_arg(device),
    )
    text = analytics.render_downloads(
        rows,
        total,
        page=page,
        page_size=page_size,
        days=_days_arg(days),
        source=source,
        device=_dev_arg(device),
    )
    kb_rows: list[list[dict]] = []
    kb_rows.append(
        [
            {"text": f"{'• ' if days == d else ''}{lbl}", "callback_data": f"a:dl:{d}:{device}:0"}
            for lbl, d in (("24h", 1), ("7d", 7), ("30d", 30), ("All", 0))
        ]
    )
    kb_rows.append(
        [
            {"text": f"{'• ' if device == d else ''}{lbl}", "callback_data": f"a:dl:{days}:{d}:0"}
            for lbl, d in (("All dev", "all"), ("Mobile", "mobile"), ("Desktop", "desktop"))
        ]
    )
    nav: list[dict] = []
    if page > 0:
        nav.append({"text": "‹ Prev", "callback_data": f"a:dl:{days}:{device}:{page - 1}"})
    nav.append({"text": "Stats", "callback_data": f"a:st:{days}:{device}:all"})
    if (page + 1) * page_size < total:
        nav.append({"text": "Next ›", "callback_data": f"a:dl:{days}:{device}:{page + 1}"})
    kb_rows.append(nav)
    return text, {"inline_keyboard": kb_rows}


def _visitors_view(
    days: int = 7,
    device: str = "all",
    action: str = "all",
    page: int = 0,
    source: str | None = None,
    page_size: int = 6,
) -> tuple[str, dict]:
    rows, total = repo.recent_visitors(
        limit=page_size,
        page=page,
        action=action,
        days=_days_arg(days),
        source_slug=source,
        device_type=_dev_arg(device),
    )
    text = analytics.render_visitors(
        rows,
        total,
        page=page,
        page_size=page_size,
        action=action,
        days=_days_arg(days),
        source=source,
        device=_dev_arg(device),
    )
    kb_rows: list[list[dict]] = [
        [
            {"text": f"{'• ' if action == a else ''}{lbl}", "callback_data": f"a:vs:{days}:{device}:{a}:0"}
            for lbl, a in (("All", "all"), ("Chatted", "chat"), ("Resume", "resume"))
        ],
        [
            {"text": f"{'• ' if days == d else ''}{lbl}", "callback_data": f"a:vs:{d}:{device}:{action}:0"}
            for lbl, d in (("24h", 1), ("7d", 7), ("30d", 30), ("All", 0))
        ],
    ]
    nav: list[dict] = []
    if page > 0:
        nav.append({"text": "‹ Prev", "callback_data": f"a:vs:{days}:{device}:{action}:{page - 1}"})
    nav.append({"text": "Stats", "callback_data": f"a:st:{days}:{device}:{action}"})
    if (page + 1) * page_size < total:
        nav.append({"text": "Next ›", "callback_data": f"a:vs:{days}:{device}:{action}:{page + 1}"})
    kb_rows.append(nav)
    return text, {"inline_keyboard": kb_rows}


def cmd_stats(chat_id: int, args: list[str]) -> None:
    days, device, action, source = _parse_filter_args(args)
    text, kb = _stats_view(days=days, device=device, action=action, source=source)
    _send(chat_id, text, kb)


def cmd_downloads(chat_id: int, args: list[str]) -> None:
    days, device, _action, source = _parse_filter_args(args)
    text, kb = _downloads_view(days=days, device=device, page=0, source=source)
    _send(chat_id, text, kb)


def cmd_visitors(chat_id: int, args: list[str]) -> None:
    days, device, action, source = _parse_filter_args(args)
    text, kb = _visitors_view(days=days, device=device, action=action, page=0, source=source)
    _send(chat_id, text, kb)


def cmd_sources(chat_id: int, page: int = 0) -> None:
    rows = repo.list_sources()
    keyboard = None
    if len(rows) > 8:
        nav = []
        if page > 0:
            nav.append({"text": "‹ Prev", "callback_data": f"s:page:{page - 1}"})
        if (page + 1) * 8 < len(rows):
            nav.append({"text": "Next ›", "callback_data": f"s:page:{page + 1}"})
        if nav:
            keyboard = {"inline_keyboard": [nav]}
    _send(chat_id, analytics.render_sources(rows, page=page), keyboard)


def cmd_addsource(chat_id: int, args: list[str], from_id: int) -> None:
    if not args:
        _send(
            chat_id,
            "Usage: <code>/addsource microsoft Microsoft Careers</code>\n"
            "The slug is the URL: <code>/visit/microsoft</code>",
        )
        return
    slug = repo.slugify(args[0])
    label = " ".join(args[1:]).strip() or None
    source = repo.ensure_source(slug, label, created_by=str(from_id))
    if label:
        # A label typed into /addsource is a rename, even if the source (or its
        # auto-derived label) already existed.
        source = repo.set_source_label(slug, label) or source
    url = campaign_url(source["slug"])
    _send(
        chat_id,
        "\n".join(
            [
                f"<b>Source ready</b> · {analytics.esc(source['label'])}",
                "",
                f"<code>{analytics.esc(url)}</code>",
                "",
                "<i>Share it anywhere. Resume downloads from this link show up here in real time.</i>",
            ]
        ),
        {
            "inline_keyboard": [
                [
                    {"text": "Copy link", "copy_text": {"text": url}},
                ]
            ]
        },
    )


def cmd_mute(chat_id: int, args: list[str], muted: bool) -> None:
    if not args:
        _send(chat_id, "Usage: /mute &lt;slug&gt;")
        return
    source = repo.set_source_muted(args[0], muted)
    if not source:
        _send(chat_id, "No such source.")
        return
    _send(
        chat_id,
        f"{'🔇 Muted' if muted else '🔔 Unmuted'} <b>{analytics.esc(source['label'])}</b>. "
        + (
            "Resume-download notifications for this source are silenced."
            if muted
            else "Resume-download notifications are back on."
        ),
    )


def cmd_ai(chat_id: int, args: list[str]) -> None:
    value = (args[0].lower() if args else "").strip()
    if value not in {"on", "off"}:
        current = repo.get_setting("ai_global", "on")
        _send(chat_id, f"Automatic answers are <b>{current}</b>. Use /ai on or /ai off.")
        return
    repo.set_setting("ai_global", value)
    _send(
        chat_id,
        "Automatic answers are <b>on</b>."
        if value == "on"
        else "Automatic answers are <b>off</b>. Every visitor message still reaches you here.",
    )


def cmd_block(chat_id: int, args: list[str], blocked: bool) -> None:
    if not args:
        _send(chat_id, "Usage: /block &lt;visitorId&gt;")
        return
    visitor_id = args[0].strip()
    if len(visitor_id) < 8 or len(visitor_id) > 64:
        _send(chat_id, "That does not look like a visitor id.")
        return
    repo.set_blocked(visitor_id, blocked)
    _send(chat_id, "Done." if blocked else "Unblocked.")


def cmd_link(chat_id: int, args: list[str]) -> None:
    if not args:
        _send(chat_id, "Usage: /link &lt;slug&gt;")
        return
    source = repo.get_source(args[0])
    if not source:
        _send(chat_id, "No such source. Create it with /addsource.")
        return
    url = campaign_url(source["slug"])
    _send(
        chat_id,
        f"<b>{analytics.esc(source['label'])}</b>\n<code>{analytics.esc(url)}</code>",
        {"inline_keyboard": [[{"text": "Copy link", "copy_text": {"text": url}}]]},
    )


# ---------------------------------------------------------------- replies


def _reply_target_key(chat_id: int) -> str:
    return f"reply_target:{chat_id}"


def _set_reply_target(chat_id: int, session_id: str, turn_id: int) -> None:
    repo.set_setting(_reply_target_key(chat_id), f"{session_id}:{turn_id}")


def _get_reply_target(chat_id: int) -> tuple[str, int] | None:
    raw = repo.get_setting(_reply_target_key(chat_id)) or ""
    if ":" not in raw:
        return None
    session_id, turn_raw = raw.rsplit(":", 1)
    if not session_id or not turn_raw.isdigit():
        return None
    return session_id, int(turn_raw)


def _clear_reply_target(chat_id: int, session_id: str | None = None) -> None:
    if session_id is not None:
        current = _get_reply_target(chat_id)
        if not current or current[0] != session_id:
            return
    repo.delete_setting(_reply_target_key(chat_id))


def _deliver_to_active_target(chat_id: int, text: str) -> bool:
    target = _get_reply_target(chat_id)
    if not target:
        return False
    session_id, turn_id = target
    session = repo.get_session(session_id)
    if not session:
        _clear_reply_target(chat_id)
        return False
    # Claim the pending turn slot if still unanswered; otherwise append a
    # synthetic follow-up turn so the owner's message always reaches the visitor.
    if owner_answer(session_id, turn_id, text):
        _send(chat_id, "✓ Sent to the visitor.")
        return True
    follow_turn = repo.add_turn(session_id, "", 0)
    if owner_answer(session_id, follow_turn["id"], text):
        _send(chat_id, "✓ Sent to the visitor.")
        return True
    return False


def _route_reply(chat_id: int, reply_to: int, text: str) -> bool:
    link = repo.lookup_link(chat_id, reply_to)
    if not link or not link.get("session_id") or not link.get("turn_id"):
        return False
    if owner_answer(str(link["session_id"]), int(link["turn_id"]), text):
        _send(chat_id, "✓ Sent to the visitor.")
    else:
        _send(
            chat_id,
            "That message already has its one answer — the visitor saw it. "
            "Send a new message to them from the widget instead.",
        )
    return True


# ---------------------------------------------------------------- updates


def handle_message(message: dict) -> None:
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    sender = (message.get("from") or {}).get("id")
    if not chat_id or not _is_owner(sender):
        return

    text = (message.get("text") or "").strip()
    reply_to = (message.get("reply_to_message") or {}).get("message_id")

    if reply_to and text and not text.startswith("/"):
        if _route_reply(chat_id, reply_to, text):
            return

    if not text:
        _send(chat_id, "I only handle text, for now.")
        return

    if not text.startswith("/"):
        if _deliver_to_active_target(chat_id, text):
            return
        _send(chat_id, "Use /help, or reply to a forwarded visitor message to answer it.")
        return

    command, args = _command(text)

    if command in {"start", "menu"}:
        cmd_start(chat_id)
    elif command == "help":
        _send(chat_id, analytics.render_help())
    elif command in {"stats", "analytics"}:
        cmd_stats(chat_id, args)
    elif command in {"downloads", "resumes"}:
        cmd_downloads(chat_id, args)
    elif command == "visitors":
        cmd_visitors(chat_id, args)
    elif command == "sources":
        cmd_sources(chat_id)
    elif command in {"addsource", "newsource"}:
        cmd_addsource(chat_id, args, sender)
    elif command == "mute":
        cmd_mute(chat_id, args, True)
    elif command == "unmute":
        cmd_mute(chat_id, args, False)
    elif command == "ai":
        cmd_ai(chat_id, args)
    elif command == "block":
        cmd_block(chat_id, args, True)
    elif command == "unblock":
        cmd_block(chat_id, args, False)
    elif command == "link":
        cmd_link(chat_id, args)
    elif command == "id":
        _send(chat_id, f"chat <code>{chat_id}</code> · you <code>{sender}</code>")
    else:
        _send(chat_id, "Unknown command. /help has the list.")


def handle_callback(callback: dict) -> None:
    sender = (callback.get("from") or {}).get("id")
    if not _is_owner(sender):
        telegram.answer_callback(callback.get("id", ""), "")
        return

    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")
    data = callback.get("data") or ""
    callback_id = callback.get("id", "")
    if not chat_id or not message_id:
        return

    parts = data.split(":")
    kind = parts[0] if parts else ""

    if kind == "menu":
        telegram.answer_callback(callback_id, "")
        target = parts[1] if len(parts) > 1 else ""
        if target == "sources":
            cmd_sources(chat_id)
        elif target == "stats":
            cmd_stats(chat_id, [])
        elif target == "downloads":
            cmd_downloads(chat_id, [])
        elif target == "help":
            _send(chat_id, analytics.render_help())
        return

    if kind == "a":
        telegram.answer_callback(callback_id, "")
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "st":
            days = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 7
            device = parts[3] if len(parts) > 3 else "all"
            action = parts[4] if len(parts) > 4 else "all"
            text, kb = _stats_view(days=days, device=device, action=action)
            telegram.edit_message(chat_id, message_id, text, kb)
        elif sub == "dl":
            days = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 7
            device = parts[3] if len(parts) > 3 else "all"
            page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
            text, kb = _downloads_view(days=days, device=device, page=page)
            telegram.edit_message(chat_id, message_id, text, kb)
        elif sub == "vs":
            days = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 7
            device = parts[3] if len(parts) > 3 else "all"
            action = parts[4] if len(parts) > 4 else "all"
            page = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
            text, kb = _visitors_view(days=days, device=device, action=action, page=page)
            telegram.edit_message(chat_id, message_id, text, kb)
        return

    if kind == "s":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        telegram.answer_callback(callback_id, "")
        rows = repo.list_sources()
        nav = []
        if page > 0:
            nav.append({"text": "‹ Prev", "callback_data": f"s:page:{page - 1}"})
        if (page + 1) * 8 < len(rows):
            nav.append({"text": "Next ›", "callback_data": f"s:page:{page + 1}"})
        telegram.edit_message(
            chat_id,
            message_id,
            analytics.render_sources(rows, page=page),
            {"inline_keyboard": [nav]} if nav else None,
        )
        return

    if kind == "t":
        action = parts[1] if len(parts) > 1 else ""
        link = repo.lookup_link(chat_id, message_id)
        if not link or not link.get("session_id"):
            telegram.answer_callback(callback_id, "Unknown message")
            return
        session_id = str(link["session_id"])
        turn_id = link.get("turn_id") or (
            int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        )
        if not turn_id:
            telegram.answer_callback(callback_id, "Unknown message")
            return
        if action == "hold":
            repo.update_session(session_id, ai_enabled=False)
            _set_reply_target(chat_id, session_id, int(turn_id))
            telegram.answer_callback(callback_id, "LLM stopped — type your reply")
            telegram.edit_message(
                chat_id,
                message_id,
                analytics.esc(message.get("text") or "")
                + "\n\n<i>✍️ You took this one — the AI is muted. Type your reply below.</i>",
                {
                    "inline_keyboard": [
                        [{"text": "Let AI answer", "callback_data": f"t:ai:{turn_id}"}]
                    ]
                },
            )
            _send(
                chat_id,
                "✍️ LLM stopped for this visitor. Type your message right here and I'll send it straight to them.",
            )
        elif action == "ai":
            _clear_reply_target(chat_id, session_id)
            repo.update_session(session_id, ai_enabled=True)
            telegram.answer_callback(callback_id, "AI is answering")
            turn = repo.get_turn(int(turn_id))
            if turn and turn["session_id"] == session_id:
                threading.Thread(
                    target=ai_answer,
                    args=(session_id, int(turn_id), turn["text"]),
                    daemon=True,
                ).start()
        return

    telegram.answer_callback(callback_id, "")


def handle_update(update: dict) -> None:
    try:
        if "message" in update:
            handle_message(update["message"])
        elif "callback_query" in update:
            handle_callback(update["callback_query"])
    except Exception as exc:  # noqa: BLE001 - a bad update must not 500 the webhook
        log.exception("failed to handle update: %s", exc)
