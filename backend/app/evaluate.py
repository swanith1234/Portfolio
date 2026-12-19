"""Structured extraction for onboarding replies.

Every reply during onboarding is evaluated by the model in the context of
what is already known and what was asked. The model returns JSON with all
identity fields the reply provides (name and organisation together), so
"hey, it's Ravi from TCS" fills both and the bot never asks for something
the visitor already said. Only values present in the reply are stored;
fields with no usable value are null and the bot follows up on just those.

Deterministic code here does not judge meaning. It builds the prompt, parses
the JSON, and bounds the value (length, printable characters).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from . import llm
from .config import get_settings

log = logging.getLogger("orbit.evaluate")


@dataclass(frozen=True)
class Field:
    """One identity field collected during onboarding."""

    name: str
    question: str
    spec: str
    reask: str
    max_len: int = 80


NAME = Field(
    name="name",
    question="What's your name?",
    spec=(
        "The visitor's own name, as a person would want to be addressed. "
        "A name is not a company, a job title, a greeting, a question or a sentence."
    ),
    reask="Hi there! Tell me your name — what should I call you?",
    max_len=60,
)

ORGANIZATION = Field(
    name="organization",
    question="Which organisation are you with?",
    spec=(
        "The company, university, college, team or professional affiliation the visitor "
        "belongs to. Replies equivalent to student, freelancer, self-employed, independent, "
        "none, not specified, skip, prefer not to say, rather not say or open to work are "
        "useful: return them as 'Student', 'Freelancer', 'Self-employed', 'Independent', "
        "'None', 'Not specified' or 'Open to work'."
    ),
    reask=(
        "No worries — which company, college or team are you with? "
        "(Say skip if you'd rather not say.)"
    ),
)

FIELDS = (NAME, ORGANIZATION)


def build_messages(
    reply: str,
    *,
    name: str | None = None,
    organization: str | None = None,
    asked: str = "",
) -> list[dict]:
    """The exact prompt sent to the model for one onboarding reply."""
    known = [
        f"- name: {name if name else '(missing)'}",
        f"- organization: {organization if organization else '(missing)'}",
    ]
    field_specs = "\n".join(f"- {f.name}: {f.spec}" for f in FIELDS)
    return [
        {
            "role": "system",
            "content": (
                "You extract the visitor's identity during onboarding on Swanith Pidugu's "
                "portfolio site.\n\n"
                f"Fields to collect:\n{field_specs}\n\n"
                "Already collected (never change these; always return null for them):\n"
                + "\n".join(known)
                + "\n\n"
                f"The bot's last question was: {asked or '(unknown)'}\n\n"
                f"The visitor replied:\n<<<\n{reply}\n>>>\n\n"
                "Return one JSON object and nothing else. No prose, no code fences. "
                "Both keys must always be present:\n"
                '{"name": "<the visitor\'s name>" or null, '
                '"organization": "<the visitor\'s organisation>" or null}\n\n'
                "Rules:\n"
                "- Extract every field the reply provides, even if the bot only asked one: "
                '"hey, it\'s Ravi from TCS" gives name "Ravi" and organization "TCS".\n'
                "- Only return values actually present in the reply. Never invent, guess, or "
                "copy a value from the already-collected fields.\n"
                "- Return null for any field the reply does not provide.\n"
                "- Clean each value: strip greetings, small talk and lead-ins such as "
                '"I am", "my name is" or "I work at", plus trailing punctuation.\n'
                "- If the reply provides neither field (greeting, small talk, a question back, "
                "gibberish), return null for both."
            ),
        },
        {"role": "user", "content": reply},
    ]


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)


def parse_json(text: str) -> dict | None:
    """Pull the JSON object out of a completion, tolerating fences and prose."""
    raw = (text or "").strip()
    fenced = _FENCE.search(raw)
    if fenced:
        raw = fenced.group(1).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(raw[start : end + 1])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _clean_value(field: Field, value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip(" \t\r\n.,;:!?\"'")
    if not cleaned or len(cleaned) > field.max_len:
        return None
    if not any(ch.isalpha() for ch in cleaned):
        return None
    return cleaned


def _fallback(field: Field, reply: str) -> str | None:
    """Offline mode (no model configured): accept the reply with hygiene only.

    Used only when OpenRouter is not configured at all (local dev/tests) so
    the chat still works without a key. When models ARE configured but every
    one fails, extract_identity() returns nothing and the bot re-asks.
    """
    value = " ".join(reply.split()).strip(" \t\r\n.,;:!?\"'")[: field.max_len]
    return value or None


def extract_identity(
    text: str,
    *,
    name: str | None = None,
    organization: str | None = None,
    asked: str = "",
) -> dict[str, str]:
    """Return the newly provided identity fields in `text` as {"name": ..., "organization": ...}.

    Only missing fields can come back; already-known fields are never
    overwritten. An empty dict means the reply provided nothing usable and
    the bot should follow up on what is still missing.
    """
    reply = " ".join((text or "").split())
    if not reply:
        return {}

    settings = get_settings()
    if not settings.openrouter_on:
        target = NAME if not name else ORGANIZATION
        value = _fallback(target, reply)
        return {target.name: value} if value else {}

    try:
        raw = llm.run_chain(
            build_messages(reply, name=name, organization=organization, asked=asked),
            # Free reasoning models sometimes spend a small budget on hidden
            # reasoning and return an empty body; 400 leaves room for JSON.
            max_tokens=400,
            timeout_ms=settings.openrouter_eval_timeout_ms,
            budget_ms=settings.openrouter_eval_budget_ms,
            min_chars=2,
        )
    except llm.ChainFailed as exc:
        # A configured evaluator that cannot answer is not a licence to store
        # unvalidated input: keep the visitor on the same question.
        log.warning("evaluator unavailable (%s); asking again", exc)
        return {}

    data = parse_json(raw)
    if data is None:
        log.info("evaluator returned no JSON; asking again")
        return {}

    found: dict[str, str] = {}
    if not name:
        value = _clean_value(NAME, data.get("name"))
        if value:
            found["name"] = value
    if not organization:
        value = _clean_value(ORGANIZATION, data.get("organization"))
        if value:
            found["organization"] = value
    if not found:
        log.info("evaluator found nothing to save in the reply; asking again")
    return found
