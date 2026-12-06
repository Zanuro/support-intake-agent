"""The web's Postgres stores (TASK-033) in the same Neon database as memory: rate-limit counters and
daily stats. Like the memory store's tests, the store tests need a real Postgres: `make
test-postgres` starts one in Docker and sets INTAKE_TEST_DATABASE_URL; without it they are skipped.
The failure tests (unreachable server, bad table name) need no database and always run."""

import asyncio
import os
import uuid
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr

from intake_agent.web.postgres_stores import PostgresRateLimitStore, PostgresStatsStore
from intake_agent.web.ratelimit import Counter, RateLimitStoreError
from intake_agent.web.stats import MetricCount, StatsStoreError

DATABASE_URL = os.environ.get("INTAKE_TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(
    DATABASE_URL is None, reason="no INTAKE_TEST_DATABASE_URL (run `make test-postgres`)"
)

NOW = datetime(2026, 12, 6, 12, 0, 20, tzinfo=UTC)
LATER = NOW + timedelta(seconds=40)
CLIENT = "f" * 64


@pytest.fixture
def table():
    """A fresh table per test, dropped afterwards."""
    name = f"intake_ops_test_{uuid.uuid4().hex[:12]}"
    yield name
    with psycopg.connect(DATABASE_URL or "", autocommit=True) as connection:
        connection.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))


def rows(table):
    with psycopg.connect(DATABASE_URL or "") as connection:
        query = sql.SQL("SELECT * FROM {} ORDER BY 1").format(sql.Identifier(table))
        return connection.execute(query).fetchall()


def limits(table):
    return PostgresRateLimitStore(SecretStr(DATABASE_URL or ""), table=table)


@needs_postgres
async def test_counters_count_up_per_key_and_the_table_is_created_on_first_use(table):
    minute = Counter(key=f"minute:1:{CLIENT}", expires_at=LATER)
    day = Counter(key=f"starts_day:1:{CLIENT}", expires_at=LATER + timedelta(hours=1))

    first = await limits(table).increment([minute, day], NOW)
    second = await limits(table).increment([minute], NOW)
    third = await limits(table).increment([day, minute], NOW)

    assert (first, second, third) == ([1, 1], [2], [2, 3])  # in the order asked


@needs_postgres
async def test_expired_windows_are_pruned(table):
    old = Counter(key=f"minute:0:{CLIENT}", expires_at=NOW)
    await limits(table).increment([old], NOW - timedelta(seconds=30))

    await limits(table).increment([Counter(key=f"minute:1:{CLIENT}", expires_at=LATER)], NOW)

    assert [row[0] for row in rows(table)] == [f"minute:1:{CLIENT}"]


@needs_postgres
async def test_concurrent_requests_are_all_counted(table):
    counter = Counter(key=f"minute:1:{CLIENT}", expires_at=LATER)
    store = limits(table)
    await store.increment([counter], NOW)  # the table exists before the race

    counts = await asyncio.gather(*(store.increment([counter], NOW) for _ in range(10)))

    assert sorted(c[0] for c in counts) == list(range(2, 12))  # atomic: no lost update


@needs_postgres
async def test_the_rate_limit_table_holds_hashed_keys_counts_and_expiry_only(table):
    await limits(table).increment([Counter(key=f"minute:1:{CLIENT}", expires_at=LATER)], NOW)

    with psycopg.connect(DATABASE_URL or "") as connection:
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s "
            "ORDER BY ordinal_position",
            (table,),
        ).fetchall()
    assert [c[0] for c in columns] == ["key", "count", "expires_at"]


async def test_an_unreachable_database_is_a_store_error_without_the_password():
    url = "postgresql://intake:sup3r-secret-pw@127.0.0.1:1/memory"
    store = PostgresRateLimitStore(SecretStr(url), timeout_s=1.0)

    with pytest.raises(RateLimitStoreError) as raised:
        await store.increment([Counter(key="minute:1:x", expires_at=LATER)], NOW)

    assert "sup3r-secret-pw" not in str(raised.value)


def test_the_table_name_cannot_carry_sql():
    with pytest.raises(ValueError, match="table"):
        PostgresRateLimitStore(SecretStr("postgresql://x"), table="limits; DROP TABLE users")


def stats(table, keep_days=90):
    return PostgresStatsStore(SecretStr(DATABASE_URL or ""), table=table, keep_days=keep_days)


TODAY = date(2026, 12, 6)


@needs_postgres
async def test_stats_add_up_per_day_and_metric_and_read_back_newest_day_first(table):
    await stats(table).add(TODAY - timedelta(days=1), {"turns": 4})
    await stats(table).add(TODAY, {"turns": 1, "conversations_started": 1})
    await stats(table).add(TODAY, {"turns": 2, "errors:llm:rate_limited": 1})

    found = await stats(table).read(TODAY - timedelta(days=1))

    assert found == [
        MetricCount(day=TODAY, metric="conversations_started", count=1),
        MetricCount(day=TODAY, metric="errors:llm:rate_limited", count=1),
        MetricCount(day=TODAY, metric="turns", count=3),
        MetricCount(day=TODAY - timedelta(days=1), metric="turns", count=4),
    ]
    assert await stats(table).read(TODAY + timedelta(days=1)) == []


@needs_postgres
async def test_stats_older_than_the_retention_are_dropped(table):
    await stats(table, keep_days=30).add(TODAY - timedelta(days=31), {"turns": 9})

    await stats(table, keep_days=30).add(TODAY, {"turns": 1})

    assert [r[0] for r in rows(table)] == [TODAY]


@needs_postgres
async def test_the_stats_table_holds_day_metric_and_count_only(table):
    await stats(table).add(TODAY, {"turns": 1})

    with psycopg.connect(DATABASE_URL or "") as connection:
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s "
            "ORDER BY ordinal_position",
            (table,),
        ).fetchall()
    assert [c[0] for c in columns] == ["day", "metric", "count"]


async def test_an_unreachable_stats_database_is_a_store_error_without_the_password():
    url = "postgresql://intake:sup3r-secret-pw@127.0.0.1:1/memory"
    store = PostgresStatsStore(SecretStr(url), timeout_s=1.0)

    with pytest.raises(StatsStoreError) as raised:
        await store.add(TODAY, {"turns": 1})
    with pytest.raises(StatsStoreError):
        await store.read(TODAY)

    assert "sup3r-secret-pw" not in str(raised.value)
