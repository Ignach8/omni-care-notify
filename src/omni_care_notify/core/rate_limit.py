"""In-memory sliding-window rate limiter for public and tenant API endpoints."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter keyed by arbitrary bucket key."""

    def __init__(self, max_requests: int = 120, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, now: float | None = None) -> tuple[bool, int, float]:
        """Evaluate and record a request hit.

        Returns:
            (allowed, remaining, retry_after_seconds)
        """
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds

        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(0.1, self.window_seconds - (current - bucket[0]))
                return False, 0, retry_after

            bucket.append(current)
            remaining = max(0, self.max_requests - len(bucket))
            return True, remaining, 0.0

    def reset(self) -> None:
        """Clear all recorded windows (useful in tests)."""
        with self._lock:
            self._hits.clear()
