"""Telegram-facing rendering. Pure functions: data in, HTML out.

Everything that comes from a visitor is escaped before it reaches Telegram,
because Telegram parses this as HTML.
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import get_settings
from .device import device_label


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
    device: dict | None = None,
) -> str:
    who = session.get("name") or "Unknown"
    org = session.get("organization") or "—"
    dev = device_label(device)
    if exchange <= 0:
        state = "<i>identity</i>"
    elif over_limit:
        state = "<i>over the AI limit — forwarded, not answered</i>"
    else:
        state = f"<i>message {exchange} of {cap}</i>"
    lines = [
        f"<b>Visitor message</b> · {esc(source.get('label') or source.get('slug'))}",
        # Field labels on purpose: without them the name/organisation line
        # reads like a chat sentence that repeats in every notification.
        f"name <b>{esc(who)}</b> · org {esc(org)}",
        state,
    ]
    if dev:
        lines.append(f"device <i>{esc(dev)}</i>")
    lines.extend(
        [
            "",
            f"<blockquote>{esc(text)}</blockquote>",
            f"visitor <code>{esc(str(session.get('visitor_id'))[:12])}</code>",
        ]
    )
    return "\n".join(lines)


def render_resume_download(
    *,
    source: dict,
    session: dict | None,
    visitor_id: str | None,
    geo: dict | None,
    device: dict | None = None,
) -> str:
    place = ", ".join(x for x in [(geo or {}).get("city"), (geo or {}).get("country")] if x)
    dev = device_label(device)
    stamp = fmt_ts(datetime.now(timezone.utc))
    lines = [
        f"<b>Resume downloaded</b> · {esc(source.get('label') or source.get('slug'))}",
        f"<code>/visit/{esc(source.get('slug'))}</code>",
        "",
        f"{stamp}" + (f" · {esc(place)}" if place else ""),
    ]
    if dev:
        lines.append(f"device <i>{esc(dev)}</i>")
    if session and (session.get("name") or session.get("organization")):
        lines.append(
            f"name <b>{esc(session.get('name') or '—')}</b> · org {esc(session.get('organization') or '—')}"
        )
    if visitor_id:
        lines.append(f"visitor <code>{esc(str(visitor_id)[:12])}</code>")
    return "\n".join(lines)


def _range_label(days: int | None) -> str:
    if days == 1:
        return "Last 24h"
    if days == 7:
        return "Last 7d"
    if days == 30:
        return "Last 30d"
    return "All time"


def _filter_badge(*, days: int | None = None, source: str | None = None, device: str | None = None, action: str | None = None) -> str:
    parts = [_range_label(days)]
    if action and action != "all":
        parts.append("Resume" if action == "resume" else "Chatted")
    if device and device in {"mobile", "desktop", "tablet"}:
        parts.append(device.capitalize())
    if source:
        parts.append(f"src:{source}")
    return " · ".join(parts)


def render_stats(
    summary: dict,
    *,
    days: int | None = None,
    source: str | None = None,
    device: str | None = None,
    action: str | None = None,
) -> str:
    badge = _filter_badge(days=days, source=source, device=device, action=action)
    lines = [
        f"<b>Stats</b> · {esc(badge)}",
        "",
        f"· Active visitors: <b>{summary['uniqueVisitors']}</b>",
        f"· Resume downloads: <b>{summary['resumeDownloads']}</b> ({summary['resumeDownloaders']} unique)",
        f"· Chatted with Zefi: <b>{summary['chatters']}</b> ({summary['chatMessages']} msgs)",
        f"· Both chat + resume: <b>{summary['bothCount']}</b>",
    ]
    if summary.get("bySource"):
        lines.append("")
        lines.append("<b>By source</b>")
        for row in summary["bySource"]:
            extra = f" · 📄 {row['resumes']}" if row.get("resumes") else ""
            lines.append(f"· {esc(row['label'])}: <b>{row['visitors']}</b>{extra}")
    if summary.get("byDevice"):
        lines.append("")
        lines.append(
            "<b>Devices:</b> "
            + " · ".join(f"{esc(r['label'])} ({r['count']})" for r in summary["byDevice"])
        )
    if summary.get("byOs"):
        lines.append(
            "<b>OS:</b> "
            + " · ".join(f"{esc(r['label'])} ({r['count']})" for r in summary["byOs"])
        )
    if summary.get("byBrowser"):
        lines.append(
            "<b>Browsers:</b> "
            + " · ".join(f"{esc(r['label'])} ({r['count']})" for r in summary["byBrowser"])
        )
    if summary.get("byLocation"):
        lines.append(
            "<b>Locations:</b> "
            + " · ".join(f"{esc(r['label'])} ({r['count']})" for r in summary["byLocation"])
        )
    if not summary["uniqueVisitors"]:
        lines.append("")
        lines.append("<i>No matching actions recorded yet.</i>")
    return "\n".join(lines)


def render_visitors(
    rows: list[dict],
    total: int,
    *,
    page: int = 0,
    page_size: int = 6,
    action: str = "all",
    days: int | None = None,
    source: str | None = None,
    device: str | None = None,
) -> str:
    badge = _filter_badge(days=days, source=source, device=device, action=action)
    lines = [f"<b>Visitors</b> · {total} total", f"<i>{esc(badge)}</i>", ""]
    if not rows:
        lines.append("<i>No matching visitors yet.</i>")
    for row in rows:
        who = row.get("name") or "Anonymous"
        org = f" · {row['organization']}" if row.get("organization") else ""
        dev = device_label(row) or "Unknown device"
        place = ", ".join(x for x in [row.get("city"), row.get("country")] if x)
        actions: list[str] = []
        if row.get("resumeDownloads"):
            actions.append(f"📄 {row['resumeDownloads']}")
        if row.get("chatMessages") or row.get("chatStarted"):
            actions.append(f"💬 {row.get('chatMessages', 0)}")
        action_str = " · ".join(actions) if actions else "—"
        lines.append(
            f"<b>{esc(who)}</b>{esc(org)}  [{action_str}]\n"
            f"   {esc(dev)}" + (f" · {esc(place)}" if place else "") + "\n"
            f"   <i>{esc(row.get('source') or 'direct')} · {fmt_ts(row.get('lastAt'))}</i>"
        )
    if total > page_size:
        pages = (total + page_size - 1) // page_size
        lines.append("")
        lines.append(f"<i>Page {page + 1} of {pages}</i>")
    return "\n".join(lines)


def render_downloads(
    rows: list[dict],
    total: int,
    *,
    page: int = 0,
    page_size: int = 6,
    days: int | None = None,
    source: str | None = None,
    device: str | None = None,
) -> str:
    badge = _filter_badge(days=days, source=source, device=device, action="resume")
    lines = [f"<b>Resume downloads</b> · {total} total", f"<i>{esc(badge)}</i>", ""]
    if not rows:
        lines.append("<i>No resume downloads match this filter yet.</i>")
    for row in rows:
        who = row.get("name") or "Anonymous"
        org = f" · {row['organization']}" if row.get("organization") else ""
        dev = device_label(row) or "Unknown device"
        place = ", ".join(x for x in [row.get("city"), row.get("country")] if x)
        vid = str(row.get("visitorId") or "")[:8]
        repeat = f" (×{row['totalDownloads']} total)" if row.get("totalDownloads", 1) > 1 else ""
        lines.append(
            f"📄 <b>{esc(who)}</b>{esc(org)}{repeat}\n"
            f"   {esc(dev)}" + (f" · {esc(place)}" if place else "") + "\n"
            f"   <i>{esc(row.get('source') or 'direct')} · {fmt_ts(row.get('at'))} · id <code>{esc(vid)}</code></i>"
        )
    if total > page_size:
        pages = (total + page_size - 1) // page_size
        lines.append("")
        lines.append(f"<i>Page {page + 1} of {pages}</i>")
    return "\n".join(lines)


def render_help() -> str:
    return "\n".join(
        [
            "<b>Zefi control panel</b>",
            "",
            "/stats [today|7d|30d|all] [mobile|desktop] [source:slug] — summary &amp; breakdowns",
            "/downloads [today|7d|30d|all] [mobile|desktop] [source:slug] — who downloaded the resume",
            "/visitors [all|chat|resume] [today|7d|30d|all] [mobile|desktop] — people &amp; actions",
            "/sources — every campaign link",
            "/addsource &lt;slug&gt; [Label] — create a link instantly",
            "/link &lt;slug&gt; — get the URL again with a copy button",
            "/mute &lt;slug&gt; · /unmute &lt;slug&gt; — silence resume-download notifications",
            "/ai on · /ai off — automatic answers",
            "/block &lt;id&gt; · /unblock &lt;id&gt; — stop a visitor chatting",
            "/id — your Telegram id",
            "",
            "<i>Every visitor message is forwarded here. Tap \"I'll answer\" to stop the AI and reply directly. "
            "You also get a notification whenever someone downloads the resume.</i>",
        ]
    )
