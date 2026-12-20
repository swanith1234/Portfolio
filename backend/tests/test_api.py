"""End-to-end API tests against a throwaway SQLite database.

Nothing external is contacted: Telegram and OpenRouter are off, so the chat
uses the deterministic knowledge base and notifications are skipped.
"""

from __future__ import annotations

import os
import tempfile
import uuid

import pytest

TMP = tempfile.mkdtemp(prefix="orbit-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{TMP}/test.db"
os.environ["VISIT_SECRET"] = "test-visit-secret"
os.environ["ADMIN_API_KEY"] = "test-admin-key"
os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test-webhook-secret"
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_OWNER_ID"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["CHAT_MAX_EXCHANGES"] = "10"
os.environ["CHAT_RATE_PER_MIN"] = "30"

from fastapi.testclient import TestClient  # noqa: E402

from app import repo  # noqa: E402
from app.main import app  # noqa: E402
from app.responder import ai_answer  # noqa: E402

ADMIN = {"x-admin-key": "test-admin-key"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def uid(prefix: str = "v") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def ip() -> str:
    return f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"


def start_chat(client, visitor: str, source: str = "direct") -> dict:
    response = client.post(
        "/api/chat/start",
        json={"visitorId": visitor, "source": source},
        headers={"x-forwarded-for": ip()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def send(client, session_id: str, text: str) -> dict:
    response = client.post("/api/chat/send", json={"sessionId": session_id, "text": text})
    assert response.status_code == 200, response.text
    return response.json()


def poll(client, session_id: str, after: int = 0) -> list[dict]:
    response = client.get(f"/api/chat/poll?sessionId={session_id}&after={after}")
    assert response.status_code == 200, response.text
    return response.json()["replies"]


def open_chat(client, visitor: str, source: str = "direct") -> str:
    data = start_chat(client, visitor, source)
    session_id = data["session"]["id"]
    send(client, session_id, "Asha Rao")
    send(client, session_id, "Acme Corp")
    return session_id


# ---------------------------------------------------------------- health


def test_health(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["store"] == "sqlite"
    assert body["telegram"] is False


def test_short_visitor_id_is_rejected(client):
    response = client.post(
        "/api/chat/start",
        json={"visitorId": "short", "source": "direct"},
    )
    assert response.status_code == 422


def test_visitor_id_with_illegal_characters_is_rejected(client):
    response = client.post(
        "/api/chat/start",
        json={"visitorId": "bad id with spaces", "source": "direct"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "bad_visitor_id"


# ---------------------------------------------------------------- resume download


def test_resume_download_is_accepted_with_telegram_off(client):
    visitor = uid()
    response = client.post(
        "/api/resume/download",
        json={"source": "linkedin", "visitorId": visitor},
        headers={"x-forwarded-for": ip()},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "notified": False}


def test_resume_download_rejects_bad_visitor_id(client):
    response = client.post(
        "/api/resume/download",
        json={"source": "linkedin", "visitorId": "bad id"},
        headers={"x-forwarded-for": ip()},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "bad_visitor_id"


def test_resume_download_is_rate_limited(client):
    address = ip()
    headers = {"x-forwarded-for": address}
    statuses = [
        client.post(
            "/api/resume/download",
            json={"source": "direct", "visitorId": uid()},
            headers=headers,
        ).status_code
        for _ in range(11)
    ]
    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429


# ---------------------------------------------------------------- chat


def test_chat_collects_identity_before_questions(client):
    visitor = uid()
    data = start_chat(client, visitor, "chat-src")
    assert data["fresh"] is True
    assert data["session"]["stage"] == "name"
    assert data["welcome"]

    after_name = send(client, data["session"]["id"], "Asha Rao")
    assert after_name["session"]["stage"] == "org"

    after_org = send(client, data["session"]["id"], "Acme Corp")
    assert after_org["session"]["stage"] == "chat"
    assert after_org["session"]["name"] == "Asha Rao"
    assert after_org["session"]["organization"] == "Acme Corp"
    assert after_org["session"]["remaining"] == 10


def _fake_evaluator(monkeypatch, verdicts):
    """Patch the model evaluator in the chat router with a scripted one."""
    from app.routers import chat as chat_router

    seen: list[dict] = []

    def fake_extract(text, *, name=None, organization=None, asked=""):
        seen.append({"text": text, "name": name, "organization": organization, "asked": asked})
        out = verdicts.get(text, {})
        # Mirror the real evaluator: never return a field that is already known.
        return {
            key: value
            for key, value in out.items()
            if not (name if key == "name" else organization)
        }

    monkeypatch.setattr(chat_router, "extract_identity", fake_extract)
    return seen


def test_onboarding_one_reply_fills_both_fields(client, monkeypatch):
    """A reply that names both the person and their company asks no second question."""
    seen = _fake_evaluator(
        monkeypatch,
        {
            "hi": {},
            "hey, it's Ravi from TCS": {"name": "Ravi", "organization": "TCS"},
        },
    )
    data = start_chat(client, uid(), "chat-src")
    sid = data["session"]["id"]

    rejected = send(client, sid, "hi")
    assert rejected["session"]["stage"] == "name"
    assert rejected["session"]["name"] is None
    assert any("Tell me your name" in m["text"] for m in rejected["messages"])

    done = send(client, sid, "hey, it's Ravi from TCS")
    assert done["session"]["stage"] == "chat"
    assert done["session"]["name"] == "Ravi"
    assert done["session"]["organization"] == "TCS"
    assert any("Thanks, Ravi." in m["text"] for m in done["messages"])
    assert not any("Which organisation" in m["text"] for m in done["messages"])
    assert seen[1]["asked"] == "What's your name?"
    assert seen[1]["name"] is None and seen[1]["organization"] is None


def test_onboarding_reasks_only_for_what_is_missing(client, monkeypatch):
    _fake_evaluator(
        monkeypatch,
        {
            "my name is Asha": {"name": "Asha"},
            "hi": {},
            "i work at acme corp": {"organization": "Acme Corp"},
        },
    )
    sid = start_chat(client, uid(), "chat-src")["session"]["id"]

    after_name = send(client, sid, "my name is Asha")
    assert after_name["session"]["stage"] == "org"
    assert after_name["session"]["name"] == "Asha"

    # Nothing usable for the organisation: re-ask, keep what is known.
    rejected = send(client, sid, "hi")
    assert rejected["session"]["stage"] == "org"
    assert rejected["session"]["organization"] is None
    assert any("No worries — which company" in m["text"] for m in rejected["messages"])

    after_org = send(client, sid, "i work at acme corp")
    assert after_org["session"]["stage"] == "chat"
    assert after_org["session"]["organization"] == "Acme Corp"
    assert any("Thanks, Asha." in m["text"] for m in after_org["messages"])


def test_onboarding_accepts_an_organisation_before_a_name(client, monkeypatch):
    seen = _fake_evaluator(
        monkeypatch,
        {
            "i work at tcs": {"organization": "TCS"},
            "Ravi": {"name": "Ravi"},
        },
    )
    sid = start_chat(client, uid(), "chat-src")["session"]["id"]

    first = send(client, sid, "i work at tcs")
    assert first["session"]["stage"] == "name"
    assert first["session"]["organization"] == "TCS"
    assert first["session"]["name"] is None
    assert any("Got it — TCS. And what's your name?" in m["text"] for m in first["messages"])

    done = send(client, sid, "Ravi")
    assert done["session"]["stage"] == "chat"
    assert done["session"]["name"] == "Ravi"
    assert done["session"]["organization"] == "TCS"
    assert any("Thanks, Ravi." in m["text"] for m in done["messages"])
    # The second evaluation knows the organisation is already stored.
    assert seen[1]["organization"] == "TCS"


def test_llm_answer_is_grounded_in_the_resume(client):
    session_id = open_chat(client, uid(), "chat-src")
    sent = send(client, session_id, "What did he build at CricClubs?")
    assert sent["turnId"] > 0
    assert sent["aiPending"] is True

    replies = [r for r in poll(client, session_id) if r["turnId"] == sent["turnId"]]
    assert len(replies) == 1
    assert "CricClubs" in replies[0]["text"] or "commentary" in replies[0]["text"].lower()


def test_client_history_is_accepted_and_capped(client):
    session_id = open_chat(client, uid(), "chat-src")
    history = [{"role": "visitor", "text": "Earlier question"}]
    response = client.post(
        "/api/chat/send",
        json={
            "sessionId": session_id,
            "text": "What did he do at Bigdoor?",
            "history": history,
        },
    )
    assert response.status_code == 200
    assert response.json()["turnId"] > 0

    too_long = [{"role": "visitor", "text": "x"}] * 21
    rejected = client.post(
        "/api/chat/send",
        json={
            "sessionId": session_id,
            "text": "One more question",
            "history": too_long,
        },
    )
    assert rejected.status_code == 422


def test_history_for_the_model_excludes_system_rows_and_keeps_answers(client):
    session_id = open_chat(client, uid(), "chat-src")
    sent = send(client, session_id, "What did he do at Bigdoor?")
    poll(client, session_id)

    rows = repo.session_history(session_id)
    assert [r["role"] for r in rows] == ["visitor", "ai"]
    assert "Bigdoor" in rows[0]["text"]
    assert rows[1]["text"]

    # Earlier history for a later turn excludes that turn itself.
    earlier = repo.session_history(session_id, before_turn_id=sent["turnId"])
    assert earlier == []


def test_exactly_one_reply_per_turn_owner_first(client):
    visitor = uid()
    session_id = open_chat(client, visitor, "chat-src")
    repo.update_session(session_id, ai_enabled=False)

    sent = send(client, session_id, "Can you tell me about his stack?")
    turn_id = sent["turnId"]
    assert sent["aiPending"] is False

    assert repo.reply_to_turn(session_id, turn_id, "I'll answer this one.", "owner") is not None
    assert repo.reply_to_turn(session_id, turn_id, "Second answer.", "owner") is None

    ai_answer(session_id, turn_id, "Can you tell me about his stack?")
    replies = [r for r in poll(client, session_id) if r["turnId"] == turn_id]
    assert len(replies) == 1
    assert replies[0]["role"] == "owner"


def test_exactly_one_reply_per_turn_ai_first(client):
    session_id = open_chat(client, uid(), "chat-src")
    sent = send(client, session_id, "What are his achievements?")
    turn_id = sent["turnId"]

    assert repo.reply_to_turn(session_id, turn_id, "Too late.", "owner") is None
    replies = [r for r in poll(client, session_id) if r["turnId"] == turn_id]
    assert len(replies) == 1
    assert replies[0]["role"] == "ai"


def test_poll_returns_only_replies_after_the_cursor(client):
    session_id = open_chat(client, uid(), "chat-src")
    first = send(client, session_id, "What did he do at Bigdoor?")
    replies = poll(client, session_id)
    assert [r["turnId"] for r in replies] == [first["turnId"]]
    last_id = replies[-1]["id"]

    assert poll(client, session_id, after=last_id) == []

    second = send(client, session_id, "What did he do at CricClubs?")
    newer = poll(client, session_id, after=last_id)
    assert [r["turnId"] for r in newer] == [second["turnId"]]


def test_cap_then_forward_without_ai(client):
    session_id = open_chat(client, uid(), "chat-src")

    for index in range(10):
        sent = send(client, session_id, f"Question number {index + 1} about his projects")
        assert sent["aiPending"] is True

    replies = poll(client, session_id)
    ai_replies = [r for r in replies if r["role"] == "ai"]
    assert len(ai_replies) == 10

    # Message 11 is past the cap: accepted, forwarded, never answered.
    over = send(client, session_id, "One more question please")
    assert over["ok"] is True
    assert over["aiPending"] is False
    assert over["session"]["overLimit"] is True
    assert over["session"]["remaining"] == 0
    assert any("passed this to Swanith" in m["text"] for m in over["messages"])

    replies = poll(client, session_id)
    assert not [r for r in replies if r["turnId"] == over["turnId"]]

    # And it keeps accepting messages afterwards.
    again = send(client, session_id, "And another one")
    assert again["ok"] is True
    assert again["session"]["overLimit"] is True
    assert again["aiPending"] is False


def test_reopening_resumes_without_resetting_the_budget(client):
    visitor = uid()
    session_id = open_chat(client, visitor, "chat-src")
    for index in range(3):
        send(client, session_id, f"Question {index}")

    again = start_chat(client, visitor, "chat-src")
    assert again["resumed"] is True
    assert again["session"]["id"] == session_id
    assert again["session"]["exchangeCount"] == 3
    assert again["session"]["remaining"] == 7
    assert "Welcome back" in again["welcome"]


def test_blocked_visitor_cannot_chat(client):
    visitor = uid()
    start_chat(client, visitor, "chat-src")
    repo.set_blocked(visitor, True)
    data = start_chat(client, visitor, "chat-src")
    assert data["blocked"] is True

    response = client.post(
        "/api/chat/send",
        json={"sessionId": start_chat(client, uid(), "chat-src")["session"]["id"], "text": "hi"},
    )
    assert response.status_code == 200


def test_blocked_visitor_send_is_refused(client):
    # Blocked after the session was opened: send must refuse too.
    visitor = uid()
    data = start_chat(client, visitor, "chat-src")
    send(client, data["session"]["id"], "Asha Rao")
    send(client, data["session"]["id"], "Acme Corp")
    repo.set_blocked(visitor, True)
    response = client.post(
        "/api/chat/send",
        json={"sessionId": data["session"]["id"], "text": "hello?"},
    )
    assert response.status_code == 403
    assert response.json()["error"] == "blocked"


def test_closed_session_is_not_found(client):
    response = client.post(
        "/api/chat/send",
        json={"sessionId": "does-not-exist", "text": "hi"},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------- admin


def test_admin_requires_the_key(client):
    assert client.get("/api/sources").status_code == 401
    assert client.get("/api/sources", headers={"x-admin-key": "wrong"}).status_code == 401
    assert client.get("/api/sources", headers=ADMIN).status_code == 200


def test_source_creation_returns_a_link(client):
    slug = f"camp-{uuid.uuid4().hex[:6]}"
    response = client.post("/api/sources", json={"slug": slug, "label": "Campaign"}, headers=ADMIN)
    assert response.status_code == 200
    body = response.json()
    assert body["source"]["slug"] == slug
    assert body["url"].endswith(f"/visit/{slug}")


def test_mute_source_endpoint(client):
    slug = f"mute-{uuid.uuid4().hex[:6]}"
    client.post("/api/sources", json={"slug": slug, "label": "Mute Me"}, headers=ADMIN)
    muted = client.post(f"/api/sources/{slug}/mute", json={"muted": True}, headers=ADMIN)
    assert muted.status_code == 200
    assert muted.json()["source"]["muted"] is True
    assert client.post("/api/sources/nope-nope/mute", json={"muted": True}, headers=ADMIN).status_code == 404


# ---------------------------------------------------------------- webhook


def test_webhook_requires_the_secret(client):
    bad = client.post(
        "/api/telegram/webhook",
        json={"update_id": 1},
        headers={"x-telegram-bot-api-secret-token": "nope"},
    )
    assert bad.status_code == 401

    good = client.post(
        "/api/telegram/webhook",
        json={"update_id": 2},
        headers={"x-telegram-bot-api-secret-token": "test-webhook-secret"},
    )
    assert good.status_code == 200
