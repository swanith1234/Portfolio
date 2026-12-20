"""Thin Telegram Bot API transport. No business logic lives here."""

from __future__ import annotations

import logging

import httpx

from .config import get_settings

log = logging.getLogger("orbit.telegram")

BOT_NAME = "Zefi"

BASE = "https://api.telegram.org"


def _url(method: str) -> str:
    return f"{BASE}/bot{get_settings().telegram_token}/{method}"


def call(method: str, payload: dict | None = None, timeout: float = 20.0) -> dict | None:
    settings = get_settings()
    if not settings.telegram_token:
        return None
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.post(_url(method), json=payload or {})
        data = response.json()
        if not data.get("ok"):
            log.warning("telegram %s failed: %s", method, data.get("description"))
            return None
        return data.get("result")
    except Exception as exc:  # noqa: BLE001 - notifications must never crash a request
        log.warning("telegram %s error: %s", method, exc)
        return None


def send_message(
    chat_id: int | str,
    text: str,
    keyboard: dict | None = None,
    *,
    disable_preview: bool = True,
) -> int | None:
    payload: dict = {
        "chat_id": chat_id,
        "text": text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_preview,
    }
    if keyboard:
        payload["reply_markup"] = keyboard
    result = call("sendMessage", payload)
    return int(result["message_id"]) if result and "message_id" in result else None


def edit_message(
    chat_id: int | str,
    message_id: int,
    text: str,
    keyboard: dict | None = None,
) -> bool:
    payload: dict = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if keyboard:
        payload["reply_markup"] = keyboard
    return call("editMessageText", payload) is not None


def answer_callback(callback_id: str, text: str = "") -> None:
    call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:200]})


def get_me() -> dict | None:
    return call("getMe")


def set_webhook(url: str, secret: str) -> bool:
    payload: dict = {
        "url": url,
        "allowed_updates": ["message", "callback_query"],
        "drop_pending_updates": True,
    }
    if secret:
        payload["secret_token"] = secret
    return call("setWebhook", payload) is not None


def delete_webhook() -> bool:
    return call("deleteWebhook", {"drop_pending_updates": False}) is not None


def get_updates(offset: int, timeout: int = 25) -> list[dict]:
    """Long poll. Only used when TELEGRAM_MODE is not `webhook`."""
    result = call(
        "getUpdates",
        {
            "offset": offset,
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        },
        timeout=timeout + 10,
    )
    return result if isinstance(result, list) else []


def set_profile() -> None:
    """Keep the bot's own name and bio in sync with the code.

    Telegram keeps these once set, so a rename in code without this call is a
    rename that never reaches the visitor. Idempotent: costs nothing if it is
    already correct.
    """
    call("setMyName", {"name": BOT_NAME})
    call(
        "setMyShortDescription",
        {"short_description": "Zefi — Swanith Pidugu's portfolio assistant and admin console."},
    )
    call(
        "setMyDescription",
        {
            "description": (
                "Zefi is the assistant behind Swanith Pidugu's 3D portfolio. "
                "Visitors' questions arrive here in real time; reply to any of them "
                "to answer the visitor yourself. You get a notification whenever "
                "someone downloads the resume. Use /addsource to create a tracked link."
            )
        },
    )


def set_commands() -> None:
    call(
        "setMyCommands",
        {
            "commands": [
                {"command": "stats", "description": "Analytics summary with filters"},
                {"command": "downloads", "description": "Who downloaded the resume"},
                {"command": "visitors", "description": "Recent visitors and actions"},
                {"command": "sources", "description": "Every campaign link"},
                {"command": "addsource", "description": "Create a tracking link: /addsource slug Label"},
                {"command": "link", "description": "Get a campaign link again"},
                {"command": "mute", "description": "Silence resume-download alerts for a source"},
                {"command": "ai", "description": "Turn automatic answers on or off"},
                {"command": "help", "description": "Everything the bot can do"},
            ]
        },
    )
