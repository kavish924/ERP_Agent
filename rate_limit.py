"""Request limits for the endpoints that spend Gemini quota (invoice processing and
policy questions), so one client, or many together, can't run up the bill or starve
everyone else.

Two sliding one-minute windows: one per client and one across all clients. Counts live
in this process's memory, which matches the deployment: Cloud Run runs a single
instance (--max-instances 1, already required by the in-memory job stream). With
several instances each would count separately.

Settings (0 turns a limit off):
  RATE_LIMIT_PER_MINUTE         per client, default 10
  RATE_LIMIT_GLOBAL_PER_MINUTE  all clients together, default 60
  TRUSTED_PROXY_HOPS            how many proxies in front of the app append to
                                X-Forwarded-For (Cloud Run: 1). 0 uses the TCP peer and
                                ignores the header, which a client could set to anything.
"""

import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

WINDOW_SECONDS = 60.0


def _setting(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, now: float | None = None) -> float:
        """Count a request for `key`. Returns 0 if allowed, else seconds until a slot frees."""
        if limit <= 0:
            return 0.0
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                return hits[0] + WINDOW_SECONDS - now
            hits.append(now)
            # Keep memory bounded: drop clients with no recent requests.
            if len(self._hits) > 10_000:
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - WINDOW_SECONDS]:
                    del self._hits[k]
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def client_ip(request: Request) -> str:
    hops = _setting("TRUSTED_PROXY_HOPS", 0)
    if hops:
        forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        # Each trusted proxy appends the address it saw; the entry `hops` from the end was
        # written by the outermost one we trust. Anything before it is client-controlled.
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def limit_gemini_calls(request: Request) -> None:
    """FastAPI dependency for every endpoint that calls Gemini."""
    ip = client_ip(request)
    wait = limiter.check(f"client:{ip}", _setting("RATE_LIMIT_PER_MINUTE", 10))
    if not wait:
        wait = limiter.check("global", _setting("RATE_LIMIT_GLOBAL_PER_MINUTE", 60))
    if wait:
        raise HTTPException(
            429,
            "Too many requests. Wait a minute and try again.",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )
