from __future__ import annotations

import math
import threading
import time
from collections import defaultdict


class SlidingWindowRateLimiter:
    """Thread-safe in-process token-bucket rate limiter (no external Redis needed for MVP)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = defaultdict(lambda: (0.0, 0.0))

    def allow(self, key: str, *, limit_per_minute: int) -> tuple[bool, int]:
        """Consume 1 token. Returns (allowed, retry_after_seconds)."""
        now = time.monotonic()
        capacity = float(limit_per_minute)
        refill_per_sec = capacity / 60.0

        with self._lock:
            tokens, last_ts = self._buckets.get(key, (capacity, now))
            elapsed = max(0.0, now - last_ts)
            tokens = min(capacity, tokens + elapsed * refill_per_sec)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return True, 0
            wait_sec = max(1, math.ceil((1.0 - tokens) / refill_per_sec))
            self._buckets[key] = (tokens, now)
            return False, wait_sec

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


_rate_limiter = SlidingWindowRateLimiter()


def get_rate_limiter() -> SlidingWindowRateLimiter:
    return _rate_limiter
