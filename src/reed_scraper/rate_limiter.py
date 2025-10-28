"""Simple rate limiter to cap outgoing requests."""

from __future__ import annotations

import random
import threading
import time
from collections import deque
from typing import Callable, Deque, Optional, Protocol


class _Sleeper(Protocol):
    def __call__(self, delay: float) -> None:  # pragma: no cover - structural typing helper
        ...


class RateLimiter:
    """Rate limiter that enforces both jittered spacing and a hard cap per period.

    The limiter sleeps before a request is executed to make sure the call pattern
    stays between the configured bounds. A small amount of randomness helps avoid
    a fully predictable cadence when scraping the public website.
    """

    def __init__(
        self,
        *,
        min_delay: float,
        max_delay: float,
        max_requests: int,
        period: float = 60.0,
        clock: Optional[Callable[[], float]] = None,
        sleeper: _Sleeper = time.sleep,
    ) -> None:
        if min_delay < 0 or max_delay < 0:
            raise ValueError("Delays must be non-negative")
        if max_delay < min_delay:
            raise ValueError("max_delay must be >= min_delay")
        if max_requests <= 0:
            raise ValueError("max_requests must be positive")
        if period <= 0:
            raise ValueError("period must be positive")

        self.min_delay = float(min_delay)
        self.max_delay = float(max_delay)
        self.max_requests = int(max_requests)
        self.period = float(period)
        self._clock: Callable[[], float] = time.monotonic if clock is None else clock
        self._sleep = sleeper
        self._events: Deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        """Block until we are allowed to perform the next request."""
        while True:
            with self._lock:
                now = self._clock()
                self._prune(now)
                if len(self._events) < self.max_requests:
                    break
                wait_for = self.period - (now - self._events[0])
            if wait_for > 0:
                self._sleep(wait_for)

        delay = random.uniform(self.min_delay, self.max_delay)
        if delay > 0:
            self._sleep(delay)

        with self._lock:
            self._events.append(self._clock())

    def respect_retry_after(self, seconds: float) -> None:
        """Sleep for a Retry-After period emitted by the server."""
        if seconds > 0:
            self._sleep(seconds)

    def _prune(self, now: float) -> None:
        boundary = now - self.period
        while self._events and self._events[0] <= boundary:
            self._events.popleft()
