"""Telegram-facing rendering. Pure functions: data in, HTML out.

Everything that comes from a visitor is escaped before it reaches Telegram,
because Telegram parses this as HTML.
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import get_settings


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(get_settings().owner_tz)
    except Exception:  # noqa: BLE001 - a bad TZ must not break notifications
        return ZoneInfo("UTC")


def fmt_ts(value: str | datetime | None, with_date: bool = True) -> str:
    if not value:
        return "—"
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    else:
        dt = value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone(_tz())
    stamp = "%d %b, %H:%M" if with_date else "%H:%M"
    return local.strftime(stamp) + " " + (local.tzname() or "")


def render_sources(rows: list[dict], page: int = 0, page_size: int = 8) -> str:
    total = len(rows)
    start = page * page_size
    chunk = rows[start : start + page_size]
    lines = [f"<b>Sources</b> · {total} total", ""]
    if not chunk:
        lines.append("<i>No sources yet. /addsource microsoft Microsoft</i>")
    for row in chunk:
        muted = " 🔇" if row["muted"] else ""
        lines.append(
            f"· <b>{esc(row['label'])}</b>{muted}\n   <code>/visit/{esc(row['slug'])}</code>"
        )
    if total > page_size:
        lines.append("")
        lines.append(f"<i>Page {page + 1} of {(total + page_size - 1) // page_size}</i>")
    return "\n".join(lines)


def render_chat_forward(
    *,
    session: dict,
    text: str,
    source: dict,
    exchange: int,
    cap: int,
    over_limit: bool,
) -> str:
    who = session.get("name") or "Unknown"
    org = session.get("organization") or "—"
    if exchange <= 0:
        state = "<i>identity</i>"
    elif over_limit:
        state = "<i>over the AI limit — forwarded, not answered</i>"
    else:
        state = f"<i>message {exchange} of {cap}</i>"
    return "\n".join(
        [
            f"<b>Visitor message</b> · {esc(source.get('label') or source.get('slug'))}",
            # Field labels on purpose: without them the name/organisation line
            # reads like a chat sentence that repeats in every notification.
            f"name <b>{esc(who)}</b> · org {esc(org)}",
            state,
            "",
            f"<blockquote>{esc(text)}</blockquote>",
            f"visitor <code>{esc(str(session.get('visitor_id'))[:12])}</code>",
        ]
    )


def render_resume_download(
    *,
    source: dict,
    session: dict | None,
    visitor_id: str | None,
    geo: dict | None,
) -> str:
    place = ", ".join(x for x in [(geo or {}).get("city"), (geo or {}).get("country")] if x)
    stamp = fmt_ts(datetime.now(timezone.utc))
    lines = [
        f"<b>Resume downloaded</b> · {esc(source.get('label') or source.get('slug'))}",
        f"<code>/visit/{esc(source.get('slug'))}</code>",
        "",
        f"{stamp}" + (f" · {esc(place)}" if place else ""),
    ]
    if session and (session.get("name") or session.get("organization")):
        lines.append(
            f"name <b>{esc(session.get('name') or '—')}</b> · org {esc(session.get('organization') or '—')}"
        )
    if visitor_id:
        lines.append(f"visitor <code>{esc(str(visitor_id)[:12])}</code>")
    return "\n".join(lines)


def render_help() -> str:
    return "\n".join(
        [
            "<b>Zefi control panel</b>",
            "",
            "/sources — every campaign link",
            "/addsource &lt;slug&gt; [Label] — create a link instantly",
            "/link &lt;slug&gt; — get the URL again with a copy button",
            "/mute &lt;slug&gt; · /unmute &lt;slug&gt; — silence resume-download notifications",
            "/ai on · /ai off — automatic answers",
            "/block &lt;id&gt; · /unblock &lt;id&gt; — stop a visitor chatting",
            "/id — your Telegram id",
            "",
            "<i>Every visitor message is forwarded here. Reply to one to answer it yourself. "
            "You also get a notification whenever someone downloads the resume.</i>",
        ]
    )
