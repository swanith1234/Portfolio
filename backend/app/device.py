"""Minimal User-Agent parsing for visitor device analytics.

Zero external dependencies — mirrors the logic from the original `ua.mjs`.
"""

from __future__ import annotations

import re


def parse_ua(ua: str | None) -> dict[str, str]:
    """Return {'device_type', 'os', 'browser'} from a User-Agent header."""
    s = str(ua or "")

    if re.search(r"iPad|Tablet|PlayBook|Silk|Android(?!.*Mobile)", s, re.I):
        device_type = "tablet"
    elif re.search(r"Mobi|iPhone|iPod|Android.*Mobile|Windows Phone|BlackBerry", s, re.I):
        device_type = "mobile"
    elif s:
        device_type = "desktop"
    else:
        device_type = "unknown"

    if re.search(r"Windows NT 10\.0", s, re.I):
        os_name = "Windows 10/11"
    elif re.search(r"Windows", s, re.I):
        os_name = "Windows"
    elif re.search(r"iPhone|iPad|iPod", s, re.I):
        os_name = "iOS"
    elif re.search(r"Android", s, re.I):
        os_name = "Android"
    elif re.search(r"Mac OS X|Macintosh", s, re.I):
        os_name = "macOS"
    elif re.search(r"CrOS", s, re.I):
        os_name = "ChromeOS"
    elif re.search(r"Linux", s, re.I):
        os_name = "Linux"
    else:
        os_name = "Other"

    # Order matters: Edge/Samsung/Opera claim Chrome, Chrome claims Safari.
    if re.search(r"Edg/", s, re.I):
        browser = "Edge"
    elif re.search(r"OPR/|Opera", s, re.I):
        browser = "Opera"
    elif re.search(r"SamsungBrowser", s, re.I):
        browser = "Samsung Internet"
    elif re.search(r"Firefox|FxiOS", s, re.I):
        browser = "Firefox"
    elif re.search(r"CriOS|Chrome/", s, re.I):
        browser = "Chrome"
    elif re.search(r"Safari/", s, re.I):
        browser = "Safari"
    else:
        browser = "Other"

    return {
        "device_type": device_type,
        "os": os_name,
        "browser": browser,
    }


def device_label(device: dict | None) -> str:
    """Short human-readable label like 'Mobile · Android · Chrome'."""
    if not device:
        return ""
    dtype = (device.get("device_type") or "").lower()
    os_name = device.get("os") or ""
    browser = device.get("browser") or ""
    kind = {
        "mobile": "Mobile",
        "tablet": "Tablet",
        "desktop": "Desktop",
    }.get(dtype, "Device")
    short_os = "Windows" if os_name == "Windows 10/11" else os_name
    parts = [p for p in (kind, short_os, browser) if p and p not in {"Other", "unknown"}]
    return " · ".join(parts) if parts else ""
