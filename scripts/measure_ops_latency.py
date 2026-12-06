"""Added latency per web request from the Postgres rate limit and stats writes (TASK-033).

Usage (a throwaway Postgres, e.g. the one `make test-postgres` starts):
    uv run python scripts/measure_ops_latency.py postgresql://intake:intake@127.0.0.1:55433/memory

Measures, N times each after one warm-up call (table creation): the rate-limit check of a
conversation start (two counters, one statement), the stats write of a turn (one upsert), and a
whole offline /api/turn through the app with the in-memory stores vs the Postgres ones. Prints
p50 / p95 in milliseconds. Each call opens its own connection, as on Vercel; against Neon add the
network round trips (TCP + TLS + auth) to these local numbers.
"""

import asyncio
import statistics
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from pydantic import SecretStr

from intake_agent.clock import SystemClock
from intake_agent.config import Settings
from intake_agent.web.composition import app_from_settings
from intake_agent.web.limits import SlidingWindowLimiter
from intake_agent.web.postgres_stores import (
    RATE_LIMIT_TABLE,
    STATS_TABLE,
    PostgresRateLimitStore,
    PostgresStatsStore,
)
from intake_agent.web.ratelimit import SharedRateLimiter

N = 200
TURNS = 100


def percentiles(samples_ms: list[float]) -> str:
    ordered = sorted(samples_ms)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return f"p50 {statistics.median(ordered):6.2f} ms  p95 {p95:6.2f} ms  (N={len(ordered)})"


async def timed(call: Callable[[], Awaitable[object]], n: int) -> list[float]:
    await call()  # warm-up: creates the table
    samples = []
    for _ in range(n):
        started = time.perf_counter()
        await call()
        samples.append((time.perf_counter() - started) * 1000)
    return samples


async def stores(url: SecretStr) -> None:
    suffix = uuid.uuid4().hex[:8]
    limit_table, stats_table = f"latency_limits_{suffix}", f"latency_stats_{suffix}"
    clock = SystemClock()
    limiter = SharedRateLimiter(
        PostgresRateLimitStore(url, table=limit_table),
        secret=SecretStr("latency-secret"),
        per_minute=1_000_000,
        starts_per_day=1_000_000,
        clock=clock,
        fallback=SlidingWindowLimiter(1_000_000, timedelta(minutes=1), clock),
    )
    stats = PostgresStatsStore(url, table=stats_table)
    today = datetime.now(UTC).date()
    turn = {"turns": 1, "errors:llm:model_fallback": 1, "model_fallbacks": 1}
    try:
        limit_ms = await timed(lambda: limiter.check("203.0.113.7", starting=True), N)
        stats_ms = await timed(lambda: stats.add(today, turn), N)
    finally:
        with psycopg.connect(url.get_secret_value(), autocommit=True) as connection:
            for table in (limit_table, stats_table):
                connection.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(table)))
    both = [a + b for a, b in zip(limit_ms, stats_ms, strict=True)]
    print(f"rate limit check (start: 2 counters) {percentiles(limit_ms)}")
    print(f"stats write (turn: 3 metrics)        {percentiles(stats_ms)}")
    print(f"both, per request                    {percentiles(both)}")


def turn_latency(settings: Settings) -> list[float]:
    client = TestClient(app_from_settings(settings))
    token = client.post("/api/start").json()["token"]
    client.post("/api/turn", json={"token": token, "text": "hello"})  # warm-up
    samples = []
    for _ in range(TURNS):
        started = time.perf_counter()
        response = client.post("/api/turn", json={"token": token, "text": "hello"})
        samples.append((time.perf_counter() - started) * 1000)
        assert response.status_code == 200, response.text
    return samples


def whole_turns(url: SecretStr) -> None:
    base = {
        "use_fakes": True,
        "web_requests_per_minute": 1_000_000,
        "web_starts_per_day": 1_000_000,
        "session_secret": SecretStr("latency-session-secret"),
    }
    memory = turn_latency(Settings(_env_file=None, **base))
    postgres = turn_latency(
        Settings(
            _env_file=None,
            **base,
            rate_limit_store="postgres",
            stats="postgres",
            memory_database_url=url,
        )
    )
    print(f"/api/turn, in-memory stores          {percentiles(memory)}")
    print(f"/api/turn, Postgres limit + stats    {percentiles(postgres)}")
    with psycopg.connect(url.get_secret_value(), autocommit=True) as connection:
        for table in (RATE_LIMIT_TABLE, STATS_TABLE):
            connection.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


def main() -> None:
    url = SecretStr(sys.argv[1])
    asyncio.run(stores(url))
    whole_turns(url)


if __name__ == "__main__":
    main()
