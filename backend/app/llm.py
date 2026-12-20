"""OpenRouter client.

Always returns an answer. If the model is missing, slow, rate limited or
erroring, the deterministic knowledge base answers instead.
"""

from __future__ import annotations

import logging
import time

import httpx

from .config import get_settings
from .knowledge import build_prompt, fallback_answer, retrieve, terms

log = logging.getLogger("orbit.llm")

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

# Anything shorter than this is a broken completion, not an answer.
MIN_ANSWER_CHARS = 20


class ChainFailed(RuntimeError):
    """No model in the fallback chain produced a usable completion."""


def _candidate_models(settings) -> list[str]:
    models: list[str] = []
    if settings.gemini_on:
        models.extend(f"gemini:{m}" for m in settings.gemini_models)
    if settings.groq_on:
        models.extend(f"groq:{m}" for m in settings.groq_models)
    if settings.openrouter_on:
        models.extend(settings.openrouter_models)
    return models


def _call(model: str, messages: list[dict], timeout: float, max_tokens: int = 320) -> str:
    settings = get_settings()
    if model.startswith("gemini:"):
        endpoint = GEMINI_ENDPOINT
        model_id = model[len("gemini:") :]
        headers = {
            "Authorization": f"Bearer {settings.gemini_key}",
            "Content-Type": "application/json",
        }
        provider = "gemini"
    elif model.startswith("groq:"):
        endpoint = GROQ_ENDPOINT
        model_id = model[len("groq:") :]
        headers = {
            "Authorization": f"Bearer {settings.groq_key}",
            "Content-Type": "application/json",
            "User-Agent": "orbit-api/2.0",
        }
        provider = "groq"
    else:
        endpoint = ENDPOINT
        model_id = model
        headers = {
            "Authorization": f"Bearer {settings.openrouter_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": settings.public_url,
            # Header values must be ASCII. An em dash here made httpx
            # raise, so every answer silently fell back to the KB.
            "X-Title": "Swanith Portfolio",
        }
        provider = "openrouter"
    with httpx.Client(timeout=timeout) as client:
        response = client.post(
            endpoint,
            headers=headers,
            json={
                "model": model_id,
                "messages": messages,
                "temperature": 0.3,
                "max_tokens": max_tokens,
            },
        )
    if response.status_code != 200:
        raise RuntimeError(f"{provider} {response.status_code}: {response.text[:160]}")
    return (response.json()["choices"][0]["message"]["content"] or "").strip()


# Hard cap on how many past messages (both sides) travel with a question.
HISTORY_MESSAGES = 10
# How many earlier exchanges may be pulled in because they match the question.
HISTORY_MATCHES = 3


def _history_messages(history: list[dict] | None) -> list[tuple[str, str]]:
    """Normalise stored rows into (role, text) chat messages.

    System/UI rows (greeting, "which organisation…") and empty texts are not
    conversation and are dropped.
    """
    out: list[tuple[str, str]] = []
    for turn in history or []:
        role = turn.get("role")
        if role not in {"visitor", "ai", "owner"}:
            continue
        content = (turn.get("text") or "").strip()
        if not content:
            continue
        out.append(("assistant" if role in {"ai", "owner"} else "user", content))
    return out


def _exchanges(messages: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """Group messages into exchanges: a visitor message and its answer(s)."""
    groups: list[list[tuple[str, str]]] = []
    for role, content in messages:
        if role == "user" or not groups:
            groups.append([(role, content)])
        else:
            groups[-1].append((role, content))
    return groups


def select_history(question: str, history: list[dict] | None) -> list[tuple[str, str]]:
    """Pick only the past exchanges that are useful context for this question.

    Two rules:
    - The latest exchange is always kept. Short follow-ups ("ok", "and that?",
      "what about it?") share no words with anything, so relevance alone
      would drop the very turn they are continuing.
    - Earlier exchanges are kept only when they share at least one content
      word with the question, best match first, at most HISTORY_MATCHES,
      returned in their original chronological order.
    """
    groups = _exchanges(_history_messages(history))
    if not groups:
        return []
    latest, earlier = groups[-1], groups[:-1]
    q_terms = set(terms(question))
    if q_terms and earlier:
        scored = []
        for index, group in enumerate(earlier):
            shared = q_terms & set(terms(" ".join(text for _, text in group)))
            if shared:
                # More shared words wins; ties go to the more recent exchange.
                scored.append((len(shared), index, group))
        scored.sort(key=lambda item: (-item[0], -item[1]))
        picked = {index: group for _, index, group in scored[:HISTORY_MATCHES]}
        earlier = [picked[i] for i in sorted(picked)]
    else:
        earlier = []
    chosen = [msg for group in (*earlier, latest) for msg in group]
    return chosen[-HISTORY_MESSAGES:]


def build_messages(question: str, history: list[dict] | None = None) -> list[dict]:
    """The exact payload sent to the model for one visitor question.

    Pure function so a prompt can be inspected (scripts/show_prompt.py) and
    tested without the network.
    """
    chunks = [hit["chunk"] for hit in retrieve(question, 3)]
    messages: list[dict] = [{"role": "system", "content": build_prompt(chunks)}]
    for role, content in select_history(question, history):
        messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question})
    return messages


def run_chain(
    messages: list[dict],
    *,
    max_tokens: int = 320,
    timeout_ms: int | None = None,
    budget_ms: int | None = None,
    min_chars: int = MIN_ANSWER_CHARS,
) -> str:
    """Send messages through the model fallback chain and return the first usable text.

    Shared by the chat answer path and the onboarding evaluator, so both get
    the same timeout, junk-completion and fall-through behaviour. Raises
    ChainFailed when every model errors, times out or returns junk.
    """
    settings = get_settings()
    timeout_ms = settings.openrouter_timeout_ms if timeout_ms is None else timeout_ms
    budget_ms = settings.openrouter_budget_ms if budget_ms is None else budget_ms
    deadline = time.monotonic() + budget_ms / 1000.0
    notes: list[str] = []
    for model in _candidate_models(settings):
        remaining = deadline - time.monotonic()
        if remaining < 2:
            notes.append("budget exhausted")
            break
        timeout = min(timeout_ms / 1000.0, remaining)
        started = time.monotonic()
        try:
            text = _call(model, messages, timeout, max_tokens=max_tokens)
        except Exception as exc:  # noqa: BLE001 - try the next model
            log.info("model %s failed in %.1fs: %s", model, time.monotonic() - started, exc)
            notes.append(f"{model}: {exc}")
            continue
        elapsed = time.monotonic() - started
        if len(text) < min_chars:
            # Free models occasionally return an empty or single-token body
            # (hidden reasoning ate the output budget). Never show that.
            log.info("model %s returned junk in %.1fs: %r", model, elapsed, text[:40])
            notes.append(f"{model}: unusable completion")
            continue
        log.info("model %s answered in %.1fs (%d chars)", model, elapsed, len(text))
        return text
    detail = " | ".join(notes) or "no models configured"
    log.warning("all models failed: %s", detail)
    raise ChainFailed(detail)


def answer(question: str, history: list[dict] | None = None) -> tuple[str, str]:
    """Return (text, source) where source is 'llm' or 'kb'."""
    settings = get_settings()
    if not settings.llm_on:
        return fallback_answer(question), "kb"

    messages = build_messages(question, history)
    try:
        text = run_chain(messages)
    except ChainFailed:
        log.warning("using knowledge base for: %s", question[:80])
        return fallback_answer(question), "kb"
    return text[:900], "llm"
