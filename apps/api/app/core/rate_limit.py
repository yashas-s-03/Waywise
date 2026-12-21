"""In-memory rate limiter for API endpoints.

Tracks (identifier, endpoint) pairs with a sliding-window counter.
Not distributed-safe; suitable for single-process deployments.
Use Redis-backed implementation for horizontal scaling (see ADR 0002).

Memory is bounded by a per-key expiry cleanup: entries older than
``window_seconds`` are pruned on every ``is_allowed`` call, and a
background ``expire`` pass removes fully-stale buckets periodically.
"""

import threading
import time
from collections import defaultdict
from collections.abc import Mapping


class RateLimiter:
    """Sliding-window rate limiter with bounded memory.

    Parameters
    ----------
    max_attempts:
        Maximum number of attempts allowed within ``window_seconds``.
    window_seconds:
        Duration of the sliding window in seconds.
    cleanup_interval_seconds:
        How often (in seconds) to run a background pass that removes
        buckets whose last hit is older than ``window_seconds``.
        Set to 0 to disable background cleanup.
    """

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 60,
        cleanup_interval_seconds: float = 30.0,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.cleanup_interval_seconds = cleanup_interval_seconds
        # key -> list of hit timestamps (monotonic time)
        self._buckets: dict[str, list[float]] = defaultdict(list)
        # key -> last hit timestamp, used for expiry pruning
        self._last_hit: dict[str, float] = {}
        self._lock = threading.RLock()
        self._last_cleanup = time.monotonic()

    def _maybe_cleanup(self) -> None:
        """Remove buckets that haven't been hit in ``window_seconds``."""
        now = time.monotonic()
        if self.cleanup_interval_seconds <= 0:
            return
        if now - self._last_cleanup < self.cleanup_interval_seconds:
            return
        self._last_cleanup = now
        cutoff = now - self.window_seconds
        stale = [k for k, t in self._last_hit.items() if t < cutoff]
        for k in stale:
            self._buckets.pop(k, None)
            self._last_hit.pop(k, None)

    def is_allowed(self, key: str, max_attempts: int | None = None) -> bool:
        """Return True if the request identified by ``key`` is allowed.

        Each allowed hit appends the current time to the key's window.
        Hits older than ``window_seconds`` are dropped on every call.
        ``max_attempts`` optionally overrides the limiter's configured limit
        for this call (used by settings that can change between requests).
        """
        limit = self.max_attempts if max_attempts is None else max_attempts
        self._maybe_cleanup()
        now = time.monotonic()
        window_start = now - self.window_seconds
        with self._lock:
            hits = [t for t in self._buckets[key] if t > window_start]
            self._buckets[key] = hits
            if len(hits) >= limit:
                # Still record the last-hit time so the bucket can be
                # expired later even though it's full.
                self._last_hit[key] = now
                return False
            hits.append(now)
            self._buckets[key] = hits
            self._last_hit[key] = now
            return True

    def reset(self, key: str | None = None) -> None:
        """Reset rate-limit state for ``key`` (or all keys if None)."""
        with self._lock:
            if key is None:
                self._buckets.clear()
                self._last_hit.clear()
            else:
                self._buckets.pop(key, None)
                self._last_hit.pop(key, None)


# Default: 5 attempts per minute per (endpoint, identifier) pair.
invite_rate_limiter = RateLimiter(max_attempts=5, window_seconds=60)
join_rate_limiter = RateLimiter(max_attempts=10, window_seconds=60)
# Auth attempts: 20 per minute per client IP.
auth_rate_limiter = RateLimiter(max_attempts=20, window_seconds=60)
# Public invite previews: 30 per minute per client IP.
invite_preview_rate_limiter = RateLimiter(max_attempts=30, window_seconds=60)
# Host-only routing endpoints, keyed by host user id.
route_preview_rate_limiter = RateLimiter(max_attempts=60, window_seconds=60)
snap_rate_limiter = RateLimiter(max_attempts=120, window_seconds=60)
# Phase 3a route-control mutating endpoints.
closure_rate_limiter = RateLimiter(max_attempts=60, window_seconds=60)
proposal_rate_limiter = RateLimiter(max_attempts=60, window_seconds=60)
proposal_action_rate_limiter = RateLimiter(max_attempts=120, window_seconds=60)


def client_ip_from_request(
    peer_ip: str | None,
    headers: Mapping[str, str],
    trusted_proxies: list[str] | None = None,
) -> str:
    """Resolve the client IP for rate limiting.

    The TCP peer address is authoritative. ``X-Forwarded-For`` is honored
    *only* when the peer is listed in ``trusted_proxies``; otherwise a client
    could spoof the header and evade the limit. When the peer is trusted, the
    rightmost hop that is not itself a trusted proxy is the client.

    ``X-Real-IP`` is intentionally ignored: it is not part of the forwarding
    chain and would be equally spoofable.
    """
    trusted = set(trusted_proxies or [])
    if peer_ip and peer_ip in trusted:
        # X-Forwarded-For: client, proxy1, proxy2
        hops = [
            hop.strip()
            for hop in headers.get("x-forwarded-for", "").split(",")
            if hop.strip()
        ]
        for hop in reversed(hops):
            if hop not in trusted:
                return hop
        if hops:
            # Every hop is a trusted proxy; the leftmost is the origin.
            return hops[0]
    return peer_ip or "unknown"
