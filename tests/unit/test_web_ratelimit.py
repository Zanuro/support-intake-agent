"""Rate limit shared across instances (TASK-033): fixed-window counters in a `RateLimitStore`, keyed
by an HMAC of the client address, with a per-minute limit on conversation requests and a daily cap
on conversation starts. A store that is down or slow fails open to this instance's own limiter."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr

from intake_agent.web.limits import SlidingWindowLimiter
from intake_agent.web.ratelimit import (
    Counter,
    InMemoryRateLimitStore,
    RateLimitStoreError,
    SharedRateLimiter,
    client_key,
)

NOW = datetime(2026, 12, 6, 12, 0, 20, tzinfo=UTC)  # 20 s into a minute window
SECRET = SecretStr("rate-limit-test-secret")
IP = "203.0.113.7"


class MovableClock:
    def __init__(self, now):
        self.current = now

    def now(self):
        return self.current


def limiter(store=None, *, clock=None, per_minute=3, starts_per_day=5, fallback_limit=100):
    clock = clock or MovableClock(NOW)
    return SharedRateLimiter(
        store if store is not None else InMemoryRateLimitStore(),
        secret=SECRET,
        per_minute=per_minute,
        starts_per_day=starts_per_day,
        clock=clock,
        fallback=SlidingWindowLimiter(fallback_limit, timedelta(minutes=1), clock),
        timeout_s=0.2,
    )


async def wait_of(limits, client, *, starting=False):
    return (await limits.check(client, starting=starting)).retry_after


async def test_a_client_is_refused_past_the_per_minute_limit_until_the_window_ends():
    clock = MovableClock(NOW)
    limits = limiter(clock=clock)

    allowed = [await wait_of(limits, IP) for _ in range(3)]
    refused = await wait_of(limits, IP)
    other = await wait_of(limits, "198.51.100.2")
    clock.current = NOW + timedelta(seconds=40)  # 12:01:00, a new window
    again = await wait_of(limits, IP)

    assert allowed == [None, None, None]
    assert refused == 40.0  # seconds until the fixed window ends (12:01:00)
    assert other is None  # counted per client
    assert again is None


async def test_conversation_starts_have_a_daily_cap_on_top_of_the_minute_limit():
    clock = MovableClock(NOW)
    limits = limiter(clock=clock, per_minute=100, starts_per_day=2)

    starts = [await wait_of(limits, IP, starting=True) for _ in range(2)]
    third = await wait_of(limits, IP, starting=True)
    a_turn = await wait_of(limits, IP)  # turns don't count against the daily start cap
    clock.current = datetime(2026, 12, 7, 0, 0, 1, tzinfo=UTC)
    tomorrow = await wait_of(limits, IP, starting=True)

    assert starts == [None, None]
    midnight = datetime(2026, 12, 7, tzinfo=UTC)
    assert third == (midnight - NOW).total_seconds()  # until the UTC day ends
    assert a_turn is None
    assert tomorrow is None


class RecordingStore(InMemoryRateLimitStore):
    def __init__(self):
        super().__init__()
        self.seen: list[Counter] = []

    async def increment(self, counters, now):
        self.seen.extend(counters)
        return await super().increment(counters, now)


async def test_the_store_never_sees_the_client_address_only_a_keyed_hash():
    store = RecordingStore()

    await limiter(store).check(IP, starting=True)

    keys = [counter.key for counter in store.seen]
    assert len(keys) == 2  # the minute counter and the daily start counter
    assert all(IP not in key and "203" not in key for key in keys)
    assert all(client_key(SECRET, IP) in key for key in keys)
    assert client_key(SECRET, IP) != client_key(SecretStr("another-secret"), IP)
    assert len(client_key(SECRET, IP)) == 64


async def test_each_counter_expires_when_its_window_ends():
    store = RecordingStore()

    await limiter(store).check(IP, starting=True)

    expiries = sorted(counter.expires_at for counter in store.seen)
    assert expiries == [
        datetime(2026, 12, 6, 12, 1, tzinfo=UTC),
        datetime(2026, 12, 7, tzinfo=UTC),
    ]


async def test_the_memory_store_forgets_expired_windows():
    store = InMemoryRateLimitStore()
    old = Counter(key="minute:1:abc", expires_at=NOW)

    await store.increment([old], NOW - timedelta(seconds=1))
    assert store.size == 1
    await store.increment([Counter(key="minute:2:abc", expires_at=NOW + timedelta(minutes=1))], NOW)

    assert store.size == 1  # the expired window was pruned


async def test_the_memory_store_stays_bounded():
    store = InMemoryRateLimitStore(max_keys=3)
    later = NOW + timedelta(minutes=1)

    for i in range(5):
        await store.increment([Counter(key=f"k{i}", expires_at=later)], NOW)

    assert store.size == 3


class BrokenStore:
    async def increment(self, counters, now):
        raise RateLimitStoreError("rate limit database failed: OperationalError")


class SlowStore:
    async def increment(self, counters, now):
        await asyncio.sleep(5)
        return [1 for _ in counters]


@pytest.mark.parametrize("store", [BrokenStore(), SlowStore()], ids=["down", "slow"])
async def test_a_store_that_is_down_or_slow_fails_open_to_the_instance_limit(store, caplog):
    caplog.set_level(logging.WARNING)
    limits = limiter(store, fallback_limit=2)

    decisions = [await limits.check(IP) for _ in range(3)]

    answers = [decision.retry_after for decision in decisions]
    assert answers[:2] == [None, None]  # the request goes on
    assert answers[2] == 60.0  # the per-instance sliding window still slows one busy client
    assert all(decision.fell_back for decision in decisions)  # counted in the stats
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings and "rate limit store" in warnings[0].getMessage()
    assert IP not in caplog.text


async def test_a_daily_cap_answer_is_never_negative_or_zero_at_the_window_edge():
    clock = MovableClock(datetime(2026, 12, 6, 23, 59, 59, 999000, tzinfo=UTC))
    limits = limiter(clock=clock, per_minute=100, starts_per_day=1)

    await wait_of(limits, IP, starting=True)
    wait = await wait_of(limits, IP, starting=True)

    assert wait is not None and wait > 0
