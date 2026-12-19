"""In-memory rate limiter for invite/join attempts.

Tracks (identifier, endpoint) pairs with a sliding-window counter.
Not distributed-safe; suitable for single-process deployments.
Use Redis-backed implementation for horizontal scaling (see ADR 0002).
"""

import time
from collections import defaultdict
from threading import Lock


class RateLimiter:
    def __init__(self, max_attempts: int = 5, window_seconds: int = 60):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._buckets: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()

    def is_allowed(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            window_start = now - self.window_seconds
            self._buckets[key] = [t for t in self._buckets[key] if t > window_start]
            if len(self._buckets[key]) >= self.max_attempts:
                return False
            self._buckets[key].append(now)
            return True


# Default: 5 attempts per minute per (endpoint, identifier) pair.
invite_rate_limiter = RateLimiter(max_attempts=5, window_seconds=60)
join_rate_limiter = RateLimiter(max_attempts=10, window_seconds=60)
