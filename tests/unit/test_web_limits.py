"""Per-IP soft limit (PRD 002 contract 4): a sliding window per client, in this instance's memory
only (best effort: each serverless instance counts on its own)."""

from datetime import UTC, datetime, timedelta

from intake_agent.web.limits import SlidingWindowLimiter

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class MovableClock:
    def __init__(self, now):
        self.current = now

    def now(self):
        return self.current


def test_a_client_is_refused_past_the_limit_until_its_oldest_request_leaves_the_window():
    clock = MovableClock(NOW)
    limiter = SlidingWindowLimiter(limit=3, window=timedelta(minutes=1), clock=clock)

    allowed = [limiter.retry_after("1.2.3.4") for _ in range(3)]
    clock.current = NOW + timedelta(seconds=20)
    refused = limiter.retry_after("1.2.3.4")
    other = limiter.retry_after("5.6.7.8")
    clock.current = NOW + timedelta(seconds=61)
    again = limiter.retry_after("1.2.3.4")

    assert allowed == [None, None, None]
    assert refused == 40.0  # seconds until the first request is a minute old
    assert other is None  # counted per client
    assert again is None


def test_memory_stays_bounded_by_forgetting_the_least_recently_seen_clients():
    clock = MovableClock(NOW)
    limiter = SlidingWindowLimiter(limit=1, window=timedelta(minutes=1), clock=clock, max_clients=2)
    limiter.retry_after("a")
    limiter.retry_after("b")
    limiter.retry_after("a")  # refused, but seen: "b" is now the stalest

    limiter.retry_after("c")

    assert limiter.retry_after("b") is None  # forgotten, so counted afresh
    assert limiter.retry_after("c") is not None  # still remembered (and still over its limit)
