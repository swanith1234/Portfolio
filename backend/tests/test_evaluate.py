"""The onboarding evaluator: model returns JSON for all identity fields.

No network: `llm.run_chain` is replaced with a scripted reply.
"""

from __future__ import annotations

import dataclasses

import pytest

from app import evaluate, llm


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    """Pretend a model is configured, independent of the developer's .env."""
    base = dataclasses.replace(evaluate.get_settings(), openrouter_key="test-key")
    monkeypatch.setattr(evaluate, "get_settings", lambda: base)


@pytest.fixture()
def chain(monkeypatch):
    calls: list[dict] = []

    def install(reply: str = "", *, fail: Exception | None = None):
        def run_chain(messages, **kwargs):
            calls.append({"messages": messages, **kwargs})
            if fail is not None:
                raise fail
            return reply

        monkeypatch.setattr(llm, "run_chain", run_chain)
        return calls

    return install


def test_prompt_carries_state_question_reply_and_both_keys():
    messages = evaluate.build_messages(
        "from TCS",
        name="Ravi",
        organization=None,
        asked="Which organisation are you with?",
    )
    system = messages[0]["content"]
    assert messages[0]["role"] == "system"
    assert "- name: Ravi" in system
    assert "- organization: (missing)" in system
    assert "The bot's last question was: Which organisation are you with?" in system
    assert "The visitor replied:\n<<<\nfrom TCS\n>>>" in system
    assert '{"name":' in system
    assert '"organization":' in system
    assert "Extract every field the reply provides" in system
    assert messages[1] == {"role": "user", "content": "from TCS"}


def test_one_reply_can_fill_both_fields(chain):
    calls = chain('{"name": "Ravi", "organization": "TCS"}')
    found = evaluate.extract_identity("hey, it's Ravi from TCS")
    assert found == {"name": "Ravi", "organization": "TCS"}
    assert calls[0]["max_tokens"] == 400
    settings = evaluate.get_settings()
    assert calls[0]["timeout_ms"] == settings.openrouter_eval_timeout_ms
    assert calls[0]["budget_ms"] == settings.openrouter_eval_budget_ms


def test_known_fields_are_never_overwritten(chain):
    chain('{"name": "Someone Else", "organization": "TCS"}')
    found = evaluate.extract_identity("from TCS", name="Ravi", organization=None, asked="Which organisation?")
    assert found == {"organization": "TCS"}


def test_fenced_and_chatty_json_is_tolerated(chain):
    chain('Sure:\n```json\n{"name": "Asha", "organization": "Acme Corp"}\n```')
    assert evaluate.extract_identity("Asha from Acme Corp") == {
        "name": "Asha",
        "organization": "Acme Corp",
    }


def test_both_null_means_nothing_to_save(chain):
    chain('{"name": null, "organization": null}')
    assert evaluate.extract_identity("hi") == {}


def test_malformed_json_means_nothing_to_save(chain):
    chain("I am not sure what you mean.")
    assert evaluate.extract_identity("hmm") == {}


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ('{"name": 123, "organization": null}', {}),
        ('{"name": "   ", "organization": "!!!"}', {}),
        ('{"name": "' + "x" * 200 + '", "organization": null}', {}),
        ('{"name": "Ravi", "organization": "x' + "y" * 200 + '"}', {"name": "Ravi"}),
    ],
)
def test_unusable_values_are_dropped(chain, reply, expected):
    chain(reply)
    assert evaluate.extract_identity("something") == expected


def test_failed_chain_saves_nothing(chain):
    chain(fail=llm.ChainFailed("all models failed"))
    assert evaluate.extract_identity("hey, it's Ravi from TCS") == {}


def test_without_a_configured_model_replies_pass_with_structural_hygiene(chain, monkeypatch):
    """Offline/dev mode: no key configured, chat must still work."""
    settings = dataclasses.replace(evaluate.get_settings(), gemini_key="", groq_key="", openrouter_key="")
    monkeypatch.setattr(evaluate, "get_settings", lambda: settings)
    assert evaluate.extract_identity("  Asha   Rao  ") == {"name": "Asha Rao"}
    assert evaluate.extract_identity("acme corp", name="Asha") == {"organization": "acme corp"}
    assert evaluate.extract_identity("") == {}
