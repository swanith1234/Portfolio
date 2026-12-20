"""The model fallback chain.

Free models are rate-limited per upstream provider, so the only thing that
matters here is that a dead, slow or empty model never reaches the visitor.
No network: `_call` is replaced with a stub that counts attempts.
"""

from __future__ import annotations

import dataclasses

import pytest

from app import llm
from app.config import get_settings


@pytest.fixture()
def chain(monkeypatch):
    """Install a model chain and a scripted `_call`; returns the call log."""
    base = get_settings()
    log: list[str] = []

    def install(models: tuple[str, ...], answers: dict[str, object]) -> list[str]:
        settings = dataclasses.replace(
            base,
            gemini_key="",
            groq_key="",
            openrouter_key="test-key",
            openrouter_models=models,
            openrouter_timeout_ms=5000,
            openrouter_budget_ms=20000,
        )
        monkeypatch.setattr(llm, "get_settings", lambda: settings)

        def _call(model: str, messages: list[dict], timeout: float, max_tokens: int = 320) -> str:
            log.append(model)
            result = answers[model]
            if isinstance(result, Exception):
                raise result
            return result

        monkeypatch.setattr(llm, "_call", _call)
        return log

    return install


def test_first_healthy_model_answers(chain):
    log = chain(("a", "b"), {"a": "answered by model a, in full", "b": "answered by model b"})
    text, source = llm.answer("What did he do at Bigdoor?", [])
    assert (text, source) == ("answered by model a, in full", "llm")
    assert log == ["a"]


def test_rate_limited_model_falls_through(chain):
    log = chain(
        ("free-a", "free-b"),
        {"free-a": RuntimeError("openrouter 429"), "free-b": "the second model answers"},
    )
    text, source = llm.answer("Which AWS services has he used?", [])
    assert (text, source) == ("the second model answers", "llm")
    assert log == ["free-a", "free-b"]


def test_empty_completion_falls_through(chain):
    # Some free reasoning models return 200 with no content at all.
    log = chain(("reasoner", "chatty"), {"reasoner": "", "chatty": "a real sentence from a model"})
    text, source = llm.answer("What is his CGPA?", [])
    assert (text, source) == ("a real sentence from a model", "llm")
    assert log == ["reasoner", "chatty"]


def test_single_token_completion_is_not_shown(chain):
    # Observed in production: a free model answered "S" to "What is his CGPA?".
    log = chain(("broken", "ok"), {"broken": "S", "ok": "His B.Tech CGPA is 8.6 out of 10."})
    text, source = llm.answer("What is his CGPA?", [])
    assert text == "His B.Tech CGPA is 8.6 out of 10."
    assert source == "llm"
    assert log == ["broken", "ok"]


def test_every_model_failing_uses_the_knowledge_base(chain):
    log = chain(
        ("a", "b"),
        {"a": RuntimeError("openrouter 500"), "b": RuntimeError("openrouter 429")},
    )
    text, source = llm.answer("What is his CGPA?", [])
    assert source == "kb"
    assert "8.6" in text
    assert log == ["a", "b"]


def test_no_api_key_never_touches_the_network(chain, monkeypatch):
    log = chain(("a",), {"a": "should not be called"})
    off = dataclasses.replace(get_settings(), gemini_key="", groq_key="", openrouter_key="", openrouter_models=("a",))
    monkeypatch.setattr(llm, "get_settings", lambda: off)
    text, source = llm.answer("What did he build at CricClubs?", [])
    assert source == "kb"
    assert text
    assert log == []


# ---------------------------------------------------------------- context sent to the model


def test_messages_pair_questions_with_their_answers():
    """History must reach the model as user/assistant pairs.

    The old code returned visitor messages only, so the model saw a stack of
    unanswered questions and kept answering the previous one ("ok" -> contact
    details again).
    """
    history = [
        {"role": "visitor", "text": "i want to connect to swanith"},
        {"role": "ai", "text": "You can reach him at swanithpidugu@gmail.com."},
        {"role": "system", "text": "Thanks, Asha Rao. Ask me anything."},
        {"role": "owner", "text": "Swanith here — happy to chat."},
        {"role": "visitor", "text": "ok"},
        {"role": "ai", "text": ""},
    ]
    # "Swanith" is in both exchanges, so both stay relevant to the question.
    msgs = llm.build_messages("Tell me about Swanith", history)
    assert msgs[0]["role"] == "system"
    assert [(m["role"], m["content"]) for m in msgs[1:]] == [
        ("user", "i want to connect to swanith"),
        ("assistant", "You can reach him at swanithpidugu@gmail.com."),
        ("assistant", "Swanith here — happy to chat."),
        ("user", "ok"),
        ("user", "Tell me about Swanith"),
    ]


def test_unrelated_earlier_exchanges_are_left_out():
    history = [
        {"role": "visitor", "text": "What did he do at Bigdoor?"},
        {"role": "ai", "text": "He built an LMS on Express and PostgreSQL at Bigdoor."},
        {"role": "visitor", "text": "ok"},
        {"role": "ai", "text": "Happy to help!"},
        {"role": "visitor", "text": "Does he know AWS?"},
        {"role": "ai", "text": "He used S3, SES, SNS and IAM at Bigdoor."},
    ]
    msgs = llm.build_messages("What is his CGPA?", history)
    # The Bigdoor and "ok" exchanges are unrelated to CGPA and dropped; the
    # latest exchange is always kept because a follow-up may depend on it.
    contents = [m["content"] for m in msgs[1:]]
    assert not any("LMS" in c or "Express" in c for c in contents)
    assert "ok" not in contents
    assert contents == ["Does he know AWS?", "He used S3, SES, SNS and IAM at Bigdoor.", "What is his CGPA?"]


def test_matching_earlier_exchange_is_kept_in_order():
    history = [
        {"role": "visitor", "text": "What did he do at Bigdoor?"},
        {"role": "ai", "text": "He built an LMS there."},
        {"role": "visitor", "text": "What is his CGPA?"},
        {"role": "ai", "text": "It is 8.6."},
        {"role": "visitor", "text": "Does he know Kubernetes?"},
        {"role": "ai", "text": "No, it is not listed."},
    ]
    msgs = llm.build_messages("Can you repeat his CGPA?", history)
    contents = [m["content"] for m in msgs[1:]]
    # The CGPA exchange matches; the Bigdoor one does not; the latest stays.
    assert "What is his CGPA?" in contents
    assert "It is 8.6." in contents
    assert not any("LMS" in c for c in contents)
    assert contents.index("What is his CGPA?") < contents.index("Does he know Kubernetes?")


def test_follow_up_without_content_words_keeps_only_the_latest_exchange():
    history = [
        {"role": "visitor", "text": "What did he do at Bigdoor?"},
        {"role": "ai", "text": "He built an LMS there."},
        {"role": "visitor", "text": "Which AWS services has he used?"},
        {"role": "ai", "text": "S3, SES, SNS and IAM."},
    ]
    msgs = llm.build_messages("ok", history)
    contents = [m["content"] for m in msgs[1:]]
    assert contents == ["Which AWS services has he used?", "S3, SES, SNS and IAM.", "ok"]


def test_at_most_three_matching_earlier_exchanges_and_hard_cap():
    history = []
    for i in range(6):
        history.append({"role": "visitor", "text": f"Tell me about project {i}"})
        history.append({"role": "ai", "text": f"Project {i} details."})
    msgs = llm.build_messages("Which project is best?", history)
    # 3 matching earlier exchanges (2 msgs each) + latest exchange (2) + question
    assert len(msgs) == 1 + (2 * llm.HISTORY_MATCHES + 2) + 1
    assert len(msgs) - 1 <= llm.HISTORY_MESSAGES + 1


def test_system_prompt_states_every_fact_once_and_names_the_focus():
    prompt = llm.build_prompt([{"title": "Education", "text": "irrelevant duplicate"}])
    assert prompt.count("### Education") == 1
    assert prompt.count("### CricClubs") == 1
    assert "Sections most relevant to the current question: Education." in prompt
    assert "How to answer:" in prompt
    assert "Do not repeat an answer you already gave" in prompt
    assert "irrelevant duplicate" not in prompt
