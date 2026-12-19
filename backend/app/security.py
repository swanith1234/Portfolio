"""IP hashing, CDN geo headers, rate limiting, admin auth and webhook auth."""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import deque

from fastapi import Header, HTTPException, Request

from .config import get_settings

# ---------------------------------------------------------------- hashing


def hash_ip(ip: str) -> str:
    settings = get_settings()
    digest = hashlib.sha256(f"{settings.visit_secret}:{ip}".encode("utf-8")).hexdigest()
    return digest[:16]


def client_ip(request: Request) -> str:
    headers = request.headers
    for key in ("cf-connecting-ip", "x-vercel-forwarded-for", "x-real-ip", "x-forwarded-for"):
        value = headers.get(key)
        if value:
            return value.split(",")[0].strip()
    return request.client.host if request.client else "0.0.0.0"


# ---------------------------------------------------------------- geo


def geo_from_headers(headers: dict[str, str]) -> dict[str, str | None]:
    """Country and city come from the CDN edge, never from a lookup on the IP."""
    country = headers.get("cf-ipcountry") or headers.get("x-vercel-ip-country") or None
    city = headers.get("x-vercel-ip-city") or headers.get("x-geo-city") or None
    region = headers.get("x-vercel-ip-country-region") or headers.get("x-geo-region") or None
    if city:
        try:
            from urllib.parse import unquote

            city = unquote(city)
        except Exception:
            pass
    if country:
        country = country.upper()[:2]
    return {
        "country": country if country and country not in {"XX", "T1"} else None,
        "city": (city or None) and city[:80],
        "region": (region or None) and region[:80],
    }


# ---------------------------------------------------------------- rate limit


class RateLimiter:
    """Sliding window per key, in process. A guard, not a ledger."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        self.limit = max(1, limit)
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            if len(self._hits) > 5000:  # keep the map from growing forever
                for stale in [k for k, v in self._hits.items() if not v][:1000]:
                    self._hits.pop(stale, None)
            return True


# ---------------------------------------------------------------- auth


def require_admin(x_admin_key: str | None = Header(default=None)) -> None:
    settings = get_settings()
    if not settings.admin_api_key:
        raise HTTPException(status_code=503, detail="admin_api_disabled")
    if not x_admin_key or not hmac.compare_digest(x_admin_key, settings.admin_api_key):
        raise HTTPException(status_code=401, detail="unauthorized")


def webhook_secret_ok(header_value: str | None) -> bool:
    settings = get_settings()
    if not settings.telegram_webhook_secret:
        return False
    return bool(header_value) and hmac.compare_digest(header_value, settings.telegram_webhook_secret)
