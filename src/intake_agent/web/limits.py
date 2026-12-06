"""Per-client soft request limit: a sliding window kept in this process's memory.

Best effort by design (PRD 002 contract 4): every serverless instance counts on its own and forgets
on a cold start, so it slows down one busy client, it is not a quota. Since TASK-033 it is the
fallback of the shared limit (`ratelimit.SharedRateLimiter`) while that limit's store is down.
"""

from collections import deque
from datetime import datetime, timedelta

from intake_agent.clock import Clock

MAX_TRACKED_CLIENTS = 10_000  # memory bound: the stalest clients are forgotten first


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window: timedelta,
        clock: Clock,
        max_clients: int = MAX_TRACKED_CLIENTS,
    ) -> None:
        self._limit = limit
        self._max_clients = max_clients
        self._window = window
        self._clock = clock
        self._seen: dict[str, deque[datetime]] = {}

    def retry_after(self, client: str) -> float | None:
        """Count a request from `client`: None when allowed, else the seconds until it would be."""
        now = self._clock.now()
        times = self._seen.pop(client, deque())
        while times and now - times[0] >= self._window:
            times.popleft()
        self._seen[client] = times  # re-inserted: the dict stays in least-recently-seen order
        if len(times) >= self._limit:
            return (times[0] + self._window - now).total_seconds()
        times.append(now)
        self._forget_stalest()
        return None

    def _forget_stalest(self) -> None:
        while len(self._seen) > self._max_clients:
            del self._seen[next(iter(self._seen))]
