"""Print exactly what the model receives for one question.

From the backend directory:

    python -m scripts.show_prompt "What did he build at CricClubs?"

    # replay the latest visitor message of a real chat, with its real history
    python -m scripts.show_prompt --session 2b6e8ae4-2b03-4200-a3ae-4dc5dcbefa0e

    # the raw JSON payload, nothing else
    python -m scripts.show_prompt --json "Does he know Kubernetes?"

Reads only. Makes no network call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import repo  # noqa: E402
from app.db import dispose  # noqa: E402
from app.llm import build_messages  # noqa: E402


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def main() -> None:
    parser = argparse.ArgumentParser(description="Show the messages sent to the model.")
    parser.add_argument("question", nargs="?", help="the visitor's question")
    parser.add_argument("--session", help="replay the latest visitor turn of this chat session")
    parser.add_argument("--json", action="store_true", help="print the raw payload")
    args = parser.parse_args()

    history: list[dict] = []
    question = args.question
    if args.session:
        rows = repo.session_history(args.session, limit=12)
        # The newest visitor message may already have an answer after it —
        # anchor on the visitor's last line and use everything before it.
        last = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["role"] == "visitor"), None)
        if last is None:
            sys.exit("that session has no visitor message yet")
        question = question or rows[last]["text"]
        history = rows[:last]
    if not question:
        parser.error("give a question, or --session <id>")

    messages = build_messages(question, history)

    if args.json:
        print(json.dumps(messages, indent=2, ensure_ascii=False))
        return

    total = sum(_tokens(m["content"]) for m in messages)
    print(f"{len(messages)} messages, ~{total} tokens total\n")
    for i, m in enumerate(messages):
        print("=" * 78)
        print(f"[{i}] {m['role'].upper()}  ({len(m['content'])} chars, ~{_tokens(m['content'])} tokens)")
        print("=" * 78)
        print(m["content"])
        print()


if __name__ == "__main__":
    try:
        main()
    finally:
        dispose()
