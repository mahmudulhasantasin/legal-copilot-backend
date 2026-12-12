"""
In-memory sliding-window rate limiter (SEC-AUTH-01).

Suitable for the current single-process deployment (Render free tier runs one
uvicorn worker). Limits reset on restart — acceptable for OTP/email abuse
protection, which only needs short windows.

Not a distributed limiter: if the app ever scales to multiple workers,
replace with a shared store (e.g. Redis). Keys are trimmed lazily on access;
long-running instances with many distinct keys keep small per-key deques.
"""

import threading
import time
from collections import defaultdict, deque
from typing import Optional

from fastapi import HTTPException

_WINDOWS: dict[str, deque[float]] = defaultdict(deque)
_LOCK = threading.Lock()


def client_ip(request) -> str:
    """Best-effort client IP behind the platform proxy (Render).

    X-Forwarded-For is `client, proxy1, proxy2...`: the first entries are
    client-controlled and spoofable, while the trusted platform proxy appends
    the real peer last. Trust the LAST hop, not the first.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(
    key: str,
    max_requests: int,
    window_seconds: float,
    detail: Optional[str] = None,
) -> None:
    """Raise HTTP 429 when `key` exceeds `max_requests` within `window_seconds`."""
    now = time.monotonic()
    with _LOCK:
        dq = _WINDOWS[key]
        cutoff = now - window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()
        # SEC-DOS-02: Periodic cleanup to prevent unbounded memory growth from millions of transient client IPs
        if len(_WINDOWS) > 1000:
            # Never evict the key currently being checked: its deque is still empty
            # until the append below, so a bare `not v` test would drop it and this
            # call's timestamp would be appended to a detached deque.
            stale_keys = [
                k for k, v in _WINDOWS.items()
                if k != key and (not v or v[-1] <= cutoff)
            ]
            for k in stale_keys:
                _WINDOWS.pop(k, None)

        if len(dq) >= max_requests:
            raise HTTPException(
                429,
                detail or "Too many requests. Please try again in a minute.",
            )
        dq.append(now)
