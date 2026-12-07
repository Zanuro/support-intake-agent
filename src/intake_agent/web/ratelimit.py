"""Rate limit shared across serverless instances (TASK-033): fixed-window counters in a store.

Every conversation request counts once in the client's current minute window; a conversation start
also counts in the client's current UTC day. The store only ever sees `client_key` (an HMAC of the
address with a server secret), never the address. Over a limit, the caller answers 429 with the
seconds until that window ends. A store that fails or is slower than `timeout_s` fails open: the
request is checked by this instance's own sliding window instead (the pre-TASK-033 behaviour),
logged at WARNING.
"""

import asyncio
import hashlib
import hmac
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from pydantic import SecretStr

from intake_agent.clock import Clock
from intake_agent.web.limits import SlidingWindowLimiter

log = logging.getLogger("intake_agent.web")

MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
MAX_TRACKED_KEYS = 20_000  # memory bound of the in-memory store (two windows per client)
DEFAULT_TIMEOUT_S = 1.5


class RateLimitStoreError(Exception):
    """The store failed (unreachable, refused, query error); the message never holds a secret."""


@dataclass(frozen=True)
class Counter:
    """One client's count in one window: `key` names the limit, the window and the client hash."""

    key: str
    expires_at: datetime  # the window's end; the store may forget the counter after it


class RateLimitStore(Protocol):
    async def increment(self, counters: Sequence[Counter], now: datetime) -> list[int]:
        """Add one to each counter (a new one starts at 0) and forget counters expired at `now`;
        the counts after, in order. Raises RateLimitStoreError."""
        ...


class InMemoryRateLimitStore:
    """This process's memory: per instance, forgotten on a cold start (tests, `make web`)."""

    def __init__(self, max_keys: int = MAX_TRACKED_KEYS) -> None:
        self._max_keys = max_keys
        self._counts: dict[str, tuple[int, datetime]] = {}

    @property
    def size(self) -> int:
        return len(self._counts)

    async def increment(self, counters: Sequence[Counter], now: datetime) -> list[int]:
        self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
        counts = []
        for counter in counters:
            count = self._counts.pop(counter.key, (0, counter.expires_at))[0] + 1
            self._counts[counter.key] = (count, counter.expires_at)  # newest last
            counts.append(count)
        while len(self._counts) > self._max_keys:
            del self._counts[next(iter(self._counts))]
        return counts


@dataclass(frozen=True)
class LimitDecision:
    retry_after: float | None  # None: allowed; else seconds until it would be
    fell_back: bool = False  # the shared store failed: this instance's limiter decided
    daily: bool = False


@dataclass(frozen=True)
class _Limit:
    name: str
    window: timedelta
    allowed: int


def client_key(secret: SecretStr, client: str) -> str:
    """What the store keeps instead of the client address: HMAC-SHA256 with a server secret."""
    key = secret.get_secret_value().encode()
    return hmac.new(key, client.encode(), hashlib.sha256).hexdigest()


class SharedRateLimiter:
    def __init__(
        self,
        store: RateLimitStore,
        *,
        secret: SecretStr,
        per_minute: int,
        starts_per_day: int,
        clock: Clock,
        fallback: SlidingWindowLimiter,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._store = store
        self._secret = secret
        self._minute = _Limit("minute", MINUTE, per_minute)
        self._day = _Limit("starts_day", DAY, starts_per_day)
        self._clock = clock
        self._fallback = fallback
        self._timeout_s = timeout_s

    async def check(self, client: str, *, starting: bool = False) -> LimitDecision:
        """Count a conversation request (`starting`: one that opens a conversation)."""
        now = self._clock.now()
        limits = [self._minute, self._day] if starting else [self._minute]
        hashed = client_key(self._secret, client)
        counters = [_counter(limit, hashed, now) for limit in limits]
        try:
            async with asyncio.timeout(self._timeout_s):
                counts = await self._store.increment(counters, now)
        except (RateLimitStoreError, TimeoutError) as exc:
            kind = "timed out" if isinstance(exc, TimeoutError) else str(exc)
            log.warning("rate limit store unavailable (%s): using this instance's limit", kind)
            return LimitDecision(self._fallback.retry_after(client), fell_back=True)
        # The daily window resets at a minute boundary, so its wait always covers
        # the minute window as well whenever both have been exceeded.
        for limit, counter, count in reversed(list(zip(limits, counters, counts, strict=True))):
            if count > limit.allowed:
                wait = max((counter.expires_at - now).total_seconds(), 1.0)
                return LimitDecision(wait, daily=limit == self._day)
        return LimitDecision(None)


def _counter(limit: _Limit, hashed_client: str, now: datetime) -> Counter:
    seconds = int(limit.window.total_seconds())
    start = math.floor(now.timestamp()) // seconds * seconds
    expires = datetime.fromtimestamp(start + seconds, UTC)
    return Counter(key=f"{limit.name}:{start}:{hashed_client}", expires_at=expires)
