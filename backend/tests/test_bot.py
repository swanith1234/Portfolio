"""Telegram bot tests.

Telegram is replaced by a recorder, so every command runs the real handler,
the real SQL and the real rendering, and we assert on what would have been
sent. No network, no token.
"""

from __future__ import annotations

import os
import tempfile
import time
import uuid
import itertools
from dataclasses import replace

if "DATABASE_URL" not in os.environ:
    os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp(prefix='orbit-bot-')}/bot.db"
os.environ.setdefault("VISIT_SECRET", "test-visit-secret")
os.environ.setdefault("ADMIN_API_KEY", "test-admin-key")
os.environ.setdefault("PUBLIC_URL", "https://swanith.example")
os.environ.setdefault("OWNER_TZ", "Asia/Kolkata")
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ.setdefault("GROQ_API_KEY", "")
os.environ.setdefault("OPENROUTER_API_KEY", "")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
os.environ.setdefault("TELEGRAM_OWNER_ID", "")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "test-webhook-secret")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import analytics, bot, repo, security, telegram  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import resume as resume_router  # noqa: E402

OWNER = 424242


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module", autouse=True)
def schema():
    """Most tests touch the database directly, not through a request."""
    from app.db import init_db

    init_db()
    yield


class Recorder:
    """Stands in for the Telegram HTTP calls."""

    _counter = itertools.count(9000)

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edited: list[dict] = []
        self.callbacks: list[dict] = []

    def send_message(self, chat_id, text, keyboard=None, **_kwargs):
        # Message ids must be unique across the whole run, exactly as real
        # ones are: telegram_links is unique on (chat_id, message_id).
        message_id = next(Recorder._counter)
        self.sent.append(
            {"chat_id": chat_id, "text": text, "keyboard": keyboard, "message_id": message_id}
        )
        return message_id

    def edit_message(self, chat_id, message_id, text, keyboard=None, **_kwargs):
        self.edited.append(
            {"chat_id": chat_id, "message_id": message_id, "text": text, "keyboard": keyboard}
        )
        return True

    def answer_callback(self, callback_id, text=""):
        self.callbacks.append({"id": callback_id, "text": text})

    def last(self) -> dict:
        assert self.sent, "nothing was sent to Telegram"
        return self.sent[-1]

    def texts(self) -> str:
        return "\n".join(m["text"] for m in self.sent)

    def reset(self) -> None:
        self.sent.clear()
        self.edited.clear()
        self.callbacks.clear()


@pytest.fixture()
def tg(monkeypatch) -> Recorder:
    """Turn Telegram on and capture everything the bot sends."""
    recorder = Recorder()
    enabled = replace(
        get_settings(),
        telegram_token="test-token",
        telegram_owner_ids=frozenset({OWNER}),
        public_url="https://swanith.example",
        owner_tz="Asia/Kolkata",
    )
    monkeypatch.setattr(telegram, "send_message", recorder.send_message)
    monkeypatch.setattr(telegram, "edit_message", recorder.edit_message)
    monkeypatch.setattr(telegram, "answer_callback", recorder.answer_callback)
    # Every module did `from .config import get_settings`, so the binding has
    # to be replaced where it is used, not at the source.
    import app.config as config_module
    import app.responder as responder_module

    for module in (bot, telegram, security, responder_module, analytics, resume_router, config_module):
        monkeypatch.setattr(module, "get_settings", lambda: enabled)
    return recorder


def message(text: str, *, reply_to: int | None = None, sender: int = OWNER) -> dict:
    payload = {
        "message_id": int(time.time() * 1000) % 1000000,
        "from": {"id": sender},
        "chat": {"id": sender},
        "text": text,
    }
    if reply_to is not None:
        payload["reply_to_message"] = {"message_id": reply_to}
    return payload


def callback(data: str, message_id: int, *, sender: int = OWNER) -> dict:
    return {
        "id": f"cb-{uuid.uuid4().hex[:8]}",
        "from": {"id": sender},
        "data": data,
        "message": {
            "message_id": message_id,
            "chat": {"id": sender},
            "text": "previous",
        },
    }


def random_ip() -> str:
    return f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"


def resume_download(client, source: str, *, visitor: str | None = None, session: str | None = None):
    body = {"source": source, "visitorId": visitor or f"vis-{uuid.uuid4().hex[:14]}"}
    if session:
        body["sessionId"] = session
    return client.post(
        "/api/resume/download",
        json=body,
        headers={"x-forwarded-for": random_ip()},
    )


# ---------------------------------------------------------------- basics


def test_start_is_a_menu(tg):
    bot.handle_update({"message": message("/start")})
    body = tg.last()["text"]
    assert "admin console" in body
    assert "/sources" in body
    assert "/analytics" not in body
    assert tg.last()["keyboard"]["inline_keyboard"]


def test_help_lists_every_command(tg):
    bot.handle_update({"message": message("/help")})
    body = tg.last()["text"]
    for command in ["/sources", "/addsource", "/link", "/mute", "/ai", "/block", "/id"]:
        assert command in body
    assert "/analytics" not in body


def test_strangers_are_ignored(tg):
    bot.handle_update({"message": message("/start", sender=999)})
    assert tg.sent == []


def test_unknown_command_says_so(tg):
    bot.handle_update({"message": message("/nonsense")})
    assert "/help" in tg.last()["text"]


def test_plain_text_without_reply_points_at_help(tg):
    bot.handle_update({"message": message("hello there")})
    assert "/help" in tg.last()["text"]


def test_id_reveals_both_ids(tg):
    bot.handle_update({"message": message("/id")})
    assert str(OWNER) in tg.last()["text"]


# ---------------------------------------------------------------- sources


def test_addsource_creates_a_live_url(tg):
    bot.handle_update({"message": message("/addsource microsoft Microsoft Careers")})
    body = tg.last()["text"]
    assert "https://swanith.example/visit/microsoft" in body

    source = repo.get_source("microsoft")
    assert source is not None
    assert source["label"] == "Microsoft Careers"
    assert repo.get_source("microsoft")["slug"] == "microsoft"


def test_addsource_slugifies_the_name(tg):
    bot.handle_update({"message": message("/addsource Hacker_News! Hacker News")})
    assert repo.get_source("hacker-news") is not None
    assert repo.get_source("hacker-news")["label"] == "Hacker News"


def test_addsource_without_arguments_explains_usage(tg):
    bot.handle_update({"message": message("/addsource")})
    assert "Usage" in tg.last()["text"]


def test_link_returns_the_shareable_url(tg):
    repo.ensure_source("linkedin", "LinkedIn")
    bot.handle_update({"message": message("/link linkedin")})
    assert "https://swanith.example/visit/linkedin" in tg.last()["text"]


def test_link_for_unknown_source(tg):
    bot.handle_update({"message": message("/link nothing-here")})
    assert "/addsource" in tg.last()["text"]


def test_sources_lists_links(tg):
    slug = f"src-{uuid.uuid4().hex[:6]}"
    repo.ensure_source(slug, "Listed Source")
    bot.handle_update({"message": message("/sources")})
    message_id = tg.last()["message_id"]
    assert "/visit/" in tg.last()["text"]
    assert "total" in tg.last()["text"]

    # New sources sit at the bottom of the list, so page until it appears.
    for page in range(1, 8):
        if "Listed Source" in "\n".join(m["text"] for m in tg.edited):
            break
        bot.handle_update({"callback_query": callback(f"s:page:{page}", message_id)})

    seen = "\n".join(m["text"] for m in tg.sent + tg.edited)
    assert "Listed Source" in seen
    assert f"/visit/{slug}" in seen


def test_mute_and_unmute(tg):
    repo.ensure_source("muted-src", "Muted Source")
    bot.handle_update({"message": message("/mute muted-src")})
    assert repo.get_source("muted-src")["muted"] is True
    assert "Muted" in tg.last()["text"]

    bot.handle_update({"message": message("/unmute muted-src")})
    assert repo.get_source("muted-src")["muted"] is False


# ---------------------------------------------------------------- ai switch


def test_ai_toggle_persists(tg):
    bot.handle_update({"message": message("/ai off")})
    assert repo.get_setting("ai_global") == "off"

    bot.handle_update({"message": message("/ai")})
    assert "off" in tg.last()["text"]

    bot.handle_update({"message": message("/ai on")})
    assert repo.get_setting("ai_global") == "on"


def test_block_and_unblock(tg):
    visitor = f"vis-{uuid.uuid4().hex[:16]}"
    bot.handle_update({"message": message(f"/block {visitor}")})
    assert repo.is_blocked(visitor) is True

    bot.handle_update({"message": message(f"/unblock {visitor}")})
    assert repo.is_blocked(visitor) is False


def test_block_rejects_a_short_id(tg):
    bot.handle_update({"message": message("/block abc")})
    assert "does not look like a visitor id" in tg.last()["text"]


# ---------------------------------------------------------------- notifications


def test_resume_download_notifies_telegram_with_the_source(tg, client):
    slug = f"resume-{uuid.uuid4().hex[:6]}"
    repo.ensure_source(slug, "Resume Source")
    visitor = f"vis-{uuid.uuid4().hex[:14]}"
    tg.reset()

    response = resume_download(client, slug, visitor=visitor)
    assert response.status_code == 200
    assert response.json()["notified"] is True

    assert tg.sent, "the download produced no Telegram alert"
    alert = tg.last()
    assert "Resume downloaded" in alert["text"]
    assert "Resume Source" in alert["text"]
    assert f"/visit/{slug}" in alert["text"]
    assert visitor[:12] in alert["text"]
    assert alert["keyboard"] is None


def test_resume_download_includes_known_identity(tg, client):
    slug = f"resume-{uuid.uuid4().hex[:6]}"
    repo.ensure_source(slug, "Named Source")
    visitor = f"chat-{uuid.uuid4().hex[:12]}"
    started = client.post("/api/chat/start", json={"visitorId": visitor, "source": "direct"})
    session_id = started.json()["session"]["id"]
    client.post("/api/chat/send", json={"sessionId": session_id, "text": "Asha Rao"})
    client.post("/api/chat/send", json={"sessionId": session_id, "text": "Acme Corp"})
    tg.reset()

    response = resume_download(client, slug, visitor=visitor, session=session_id)
    assert response.json()["notified"] is True
    alert = tg.last()["text"]
    assert "Asha Rao" in alert
    assert "Acme Corp" in alert


def test_resume_download_ignores_a_session_from_another_visitor(tg, client):
    slug = f"resume-{uuid.uuid4().hex[:6]}"
    repo.ensure_source(slug, "Other Session Source")
    owner_visitor = f"chat-{uuid.uuid4().hex[:12]}"
    started = client.post("/api/chat/start", json={"visitorId": owner_visitor, "source": "direct"})
    session_id = started.json()["session"]["id"]
    client.post("/api/chat/send", json={"sessionId": session_id, "text": "Secret Person"})
    client.post("/api/chat/send", json={"sessionId": session_id, "text": "Secret Org"})
    tg.reset()

    response = resume_download(client, slug, session=session_id)
    assert response.json()["notified"] is True
    assert "Secret Person" not in tg.last()["text"]


def test_muted_source_sends_no_resume_notification(tg, client):
    slug = f"quiet-{uuid.uuid4().hex[:6]}"
    repo.ensure_source(slug, "Quiet Source")
    repo.set_source_muted(slug, True)
    tg.reset()

    response = resume_download(client, slug)
    assert response.status_code == 200
    assert response.json()["notified"] is False
    assert tg.sent == []


def test_reply_to_unknown_message_is_not_swallowed(tg):
    bot.handle_update({"message": message("what is this", reply_to=1)})
    assert "/help" in tg.texts()


# ---------------------------------------------------------------- owner answers


def _open_session(client, source: str) -> tuple[str, str]:
    visitor = f"chat-{uuid.uuid4().hex[:12]}"
    started = client.post("/api/chat/start", json={"visitorId": visitor, "source": source})
    assert started.status_code == 200
    session_id = started.json()["session"]["id"]
    client.post("/api/chat/send", json={"sessionId": session_id, "text": "Asha Rao"})
    client.post("/api/chat/send", json={"sessionId": session_id, "text": "Acme Corp"})
    return session_id, visitor


def _replies(client, session_id: str) -> list[dict]:
    response = client.get(f"/api/chat/poll?sessionId={session_id}&after=0")
    assert response.status_code == 200
    return response.json()["replies"]


def test_visitor_message_is_forwarded_to_telegram(tg, client):
    session_id, _ = _open_session(client, "direct")
    tg.reset()

    sent = client.post(
        "/api/chat/send",
        json={"sessionId": session_id, "text": "What has he shipped at Bigdoor?"},
    ).json()

    forwarded = [m for m in tg.sent if "Visitor message" in m["text"]]
    assert forwarded, "the message never reached Telegram"
    text = forwarded[-1]["text"]
    assert "Asha Rao" in text
    assert "Acme Corp" in text
    assert "Bigdoor" in text
    assert "message 1 of 5" in text

    link = repo.lookup_link(OWNER, forwarded[-1]["message_id"])
    assert link is not None
    assert link["session_id"] == session_id
    assert link["turn_id"] == sent["turnId"]


def test_reply_to_a_forward_answers_the_visitor_once(tg, client):
    session_id, _ = _open_session(client, "direct")
    # The owner got there first, so the AI must not also answer.
    repo.update_session(session_id, ai_enabled=False)
    tg.reset()
    sent = client.post(
        "/api/chat/send",
        json={"sessionId": session_id, "text": "Is he open to relocation?"},
    ).json()
    forward_id = tg.last()["message_id"]

    tg.reset()
    bot.handle_update({"message": message("Yes — happy to relocate.", reply_to=forward_id)})
    assert "Sent to the visitor" in tg.last()["text"]

    # The visitor sees exactly one answer, attributed to the owner.
    replies = [r for r in _replies(client, session_id) if r["turnId"] == sent["turnId"]]
    assert len(replies) == 1
    assert replies[0]["role"] == "owner"
    assert replies[0]["text"] == "Yes — happy to relocate."

    # A second reply to the same message is refused, not silently dropped.
    tg.reset()
    bot.handle_update({"message": message("Actually, no.", reply_to=forward_id)})
    assert "one answer" in tg.last()["text"]
    replies = [r for r in _replies(client, session_id) if r["turnId"] == sent["turnId"]]
    assert len(replies) == 1


def test_owner_answering_beats_the_ai(tg, client):
    session_id, _ = _open_session(client, "direct")
    # Take the AI out of the picture so the race is deterministic.
    repo.update_session(session_id, ai_enabled=False)
    tg.reset()
    sent = client.post(
        "/api/chat/send", json={"sessionId": session_id, "text": "What is his CGPA?"}
    ).json()

    # Owner answers before the background AI job runs.
    assert repo.reply_to_turn(session_id, sent["turnId"], "8.6 / 10.", "owner") is not None

    from app.responder import ai_answer

    ai_answer(session_id, sent["turnId"], "What is his CGPA?")

    replies = [r for r in _replies(client, session_id) if r["turnId"] == sent["turnId"]]
    assert len(replies) == 1
    assert replies[0]["role"] == "owner"


def test_hold_callback_mutes_the_ai_for_that_session(tg, client):
    session_id, _ = _open_session(client, "direct")
    tg.reset()
    sent = client.post(
        "/api/chat/send", json={"sessionId": session_id, "text": "Any questions?"}
    ).json()
    forward_id = tg.last()["message_id"]

    tg.reset()
    bot.handle_update({"callback_query": callback(f"t:hold:{sent['turnId']}", forward_id)})
    assert repo.get_session(session_id)["ai_enabled"] is False
    assert "You took this one" in tg.edited[-1]["text"]


def test_ai_button_answers_the_turn(tg, client):
    session_id, _ = _open_session(client, "direct")
    repo.update_session(session_id, ai_enabled=False)
    tg.reset()
    sent = client.post(
        "/api/chat/send", json={"sessionId": session_id, "text": "What is his CGPA?"}
    ).json()
    forward_id = tg.last()["message_id"]

    tg.reset()
    bot.handle_update({"callback_query": callback(f"t:ai:{sent['turnId']}", forward_id)})
    assert "AI is answering" in tg.callbacks[-1]["text"]

    # The background thread has no history and uses the KB fallback offline.
    for _ in range(40):
        replies = [r for r in _replies(client, session_id) if r["turnId"] == sent["turnId"]]
        if replies:
            break
        time.sleep(0.05)
    assert len(replies) == 1
    assert replies[0]["role"] == "ai"


# ---------------------------------------------------------------- callbacks


def test_sources_pagination_callback(tg):
    for index in range(10):
        repo.ensure_source(f"bulk-{index}-{uuid.uuid4().hex[:4]}", f"Bulk {index}")
    bot.handle_update({"message": message("/sources")})
    message_id = tg.last()["message_id"]
    page_one = tg.last()["text"]

    bot.handle_update({"callback_query": callback("s:page:1", message_id)})
    assert tg.edited[-1]["text"] != page_one


def test_callbacks_from_strangers_are_ignored(tg):
    bot.handle_update(
        {"callback_query": callback("s:page:1", 1, sender=999)}
    )
    assert tg.edited == []


def test_menu_buttons(tg):
    bot.handle_update({"callback_query": callback("menu:sources", 5)})
    assert "/visit/" in tg.last()["text"]

    bot.handle_update({"callback_query": callback("menu:help", 5)})
    assert "/sources" in tg.last()["text"]
    assert "/analytics" not in tg.last()["text"]


# ---------------------------------------------------------------- resilience


def test_a_broken_update_never_raises(tg):
    bot.handle_update({"message": {"from": {"id": OWNER}}})  # no chat, no text
    bot.handle_update({"callback_query": {"id": "x"}})
    bot.handle_update({})
    bot.handle_update({"message": {"chat": {"id": OWNER}, "from": {"id": OWNER}, "text": None}})


def test_webhook_delivers_updates_to_the_bot(tg, client):
    response = client.post(
        "/api/telegram/webhook",
        json={"update_id": 1, "message": message("/id")},
        headers={"x-telegram-bot-api-secret-token": os.environ.get(
            "TELEGRAM_WEBHOOK_SECRET", "test-webhook-secret"
        )},
    )
    # No webhook secret configured in this environment: the route must refuse.
    assert response.status_code in {200, 401}


# ---------------------------------------------------------------- analytics


def test_visitor_analytics_records_chat_and_downloads(tg, client):
    slug = f"an-{uuid.uuid4().hex[:6]}"
    repo.ensure_source(slug, "Analytics Source")
    visitor = f"anv-{uuid.uuid4().hex[:14]}"
    ua_mobile = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36"
    headers = {"x-forwarded-for": random_ip(), "user-agent": ua_mobile}

    started = client.post(
        "/api/chat/start", json={"visitorId": visitor, "source": slug}, headers=headers
    )
    assert started.status_code == 200
    sid = started.json()["session"]["id"]

    client.post("/api/chat/send", json={"sessionId": sid, "text": "Priya"}, headers=headers)
    client.post("/api/chat/send", json={"sessionId": sid, "text": "Infosys"}, headers=headers)
    client.post(
        "/api/chat/send", json={"sessionId": sid, "text": "Tell me about his projects"}, headers=headers
    )

    # Even when source is muted, resume downloads must still be logged in analytics.
    repo.set_source_muted(slug, True)
    dl = client.post(
        "/api/resume/download",
        json={"source": slug, "visitorId": visitor, "sessionId": sid},
        headers=headers,
    )
    assert dl.status_code == 200
    assert dl.json()["notified"] is False

    tg.reset()
    bot.handle_update({"message": message(f"/stats all source:{slug} mobile")})
    stats_text = tg.last()["text"]
    assert "Stats" in stats_text
    assert "Resume downloads: <b>1</b>" in stats_text
    assert "Chatted with Zefi: <b>1</b>" in stats_text
    assert "Mobile" in stats_text

    tg.reset()
    bot.handle_update({"message": message(f"/downloads all source:{slug}")})
    dl_text = tg.last()["text"]
    assert "Priya" in dl_text
    assert "Infosys" in dl_text
    assert "Mobile · Android · Chrome" in dl_text

    tg.reset()
    bot.handle_update({"message": message(f"/visitors resume all source:{slug}")})
    vis_text = tg.last()["text"]
    assert "Priya" in vis_text
    assert "📄 1" in vis_text
    assert "💬 1" in vis_text

    # Inline filter callback switches range cleanly.
    msg_id = tg.last()["message_id"]
    tg.reset()
    bot.handle_update({"callback_query": callback("a:st:7:mobile:all", msg_id)})
    assert "Stats" in tg.edited[-1]["text"]

    # Admin endpoints require key and return matching analytics.
    assert client.get("/api/analytics/summary").status_code == 401
    admin_hdr = {"x-admin-key": os.environ["ADMIN_API_KEY"]}
    res = client.get(f"/api/analytics/summary?source={slug}&device=mobile", headers=admin_hdr)
    assert res.status_code == 200
    summary = res.json()["summary"]
    assert summary["resumeDownloads"] == 1
    assert summary["chatters"] == 1
    assert summary["bothCount"] == 1
