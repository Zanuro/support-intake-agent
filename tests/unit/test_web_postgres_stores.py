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
        connection.execute(
            sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(f"{name}_reviews"))
        )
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


@needs_postgres
async def test_event_archive_keeps_closed_events_across_instances_without_free_text(table):
    from pathlib import Path

    from intake_agent.domain.record import ConversationRecord
    from intake_agent.storage.archive import private_record
    from intake_agent.storage.port import StorageError
    from intake_agent.web.postgres_stores import PostgresEventArchive

    url = SecretStr(DATABASE_URL or "")
    secret = SecretStr("private-test-key")
    closed = ConversationRecord.model_validate_json(
        await asyncio.to_thread(Path("public/demo/records/happy_path.json").read_bytes)
    )
    closed.started_at = datetime.now(UTC)
    early = closed.model_copy(deep=True)
    from intake_agent.domain.intake_state import ConversationStatus

    early.summary = None
    early.ended_at = None
    early.close_reason = None
    early.status = ConversationStatus.IN_PROGRESS
    early.turns = early.turns[:1]
    early.field_events = []
    first = PostgresEventArchive(url, secret, table=table)
    assert await first.save(early)
    restarted = PostgresEventArchive(url, secret, table=table)
    before_summary = closed.model_copy(update={"summary": None})
    await restarted.save(before_summary)
    await restarted.save(closed)
    await restarted.save(closed)
    with pytest.raises(StorageError):
        await restarted.save(early)
    async with await psycopg.AsyncConnection.connect(url.get_secret_value()) as db:
        cursor = await db.execute(
            sql.SQL("SELECT archive_id, events FROM {}").format(sql.Identifier(table))
        )
        rows = await cursor.fetchall()
    assert len(rows) == 1
    key, events = rows[0]
    assert len(key) == 64 and key != closed.conversation_id
    assert events == private_record(closed).model_dump(mode="json")

    async with await psycopg.AsyncConnection.connect(url.get_secret_value(), autocommit=True) as db:
        await db.execute(
            sql.SQL("INSERT INTO {} VALUES (%s, now() - interval '1 minute', %s)").format(
                sql.Identifier(table)
            ),
            ("expired", "{}"),
        )
    assert await restarted.purge_expired() == 1
    assert await restarted.purge_expired() == 0


@needs_postgres
def test_web_stores_new_sessions_as_private_events_and_protects_cleanup():
    from fastapi.testclient import TestClient
    from psycopg.conninfo import make_conninfo

    from intake_agent.config import Settings
    from intake_agent.web.composition import app_from_settings

    schema = f"intake_archive_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(DATABASE_URL or "", autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            url = make_conninfo(DATABASE_URL or "", options=f"-c search_path={schema}")
            settings = Settings(
                use_fakes=True, session_secret=SecretStr("local-test-only")
            ).model_copy(
                update={
                    "event_archive": "postgres",
                    "memory_database_url": SecretStr(url),
                    "archive_cron_secret": SecretStr("private-cron"),
                }
            )
            web = TestClient(app_from_settings(settings))
            assert web.get("/api/health").json()["event_archive_days"] == 90
            first = web.post("/api/start").json()
            message = "My name is Avery, my email is avery@example.com, my order is NG-482913."
            turn = web.post("/api/turn", json={"token": first["token"], "text": message}).json()
            assert turn["token"]
            table = sql.Identifier(schema, "intake_conversation_events")
            scan = sql.SQL("SELECT events, expires_at FROM {}").format(table)
            partial = db.execute(scan).fetchone()
            assert partial and len(partial[0]["turns"]) >= 3
            closing = web.post("/api/end", json={"token": turn["token"]}).json()
            assert closing["record"]["ended_at"]
            row = db.execute(scan).fetchone()
            assert row and row[0]["summarised"] and row[0]["status"] == closing["record"]["status"]
            assert "Avery" not in str(row) and "avery@" not in str(row) and "482913" not in str(row)
            assert len(row[0]["turns"]) == len(closing["record"]["turns"])
            # Existing browser-only tokens continue privately after the operator enables archiving.
            old = TestClient(
                app_from_settings(settings.model_copy(update={"event_archive": "off"}))
            )
            old_token = old.post("/api/start").json()["token"]
            assert web.post("/api/end", json={"token": old_token}).is_success
            assert len(db.execute(scan).fetchall()) == 1
            db.execute(sql.SQL("UPDATE {} SET expires_at = now()").format(table))
            assert web.get("/api/ops/expire-events").status_code == 403
            assert web.get(
                "/api/ops/expire-events", headers={"Authorization": "Bearer private-cron"}
            ).json() == {"deleted": 1}
            assert db.execute(scan).fetchall() == []
            handoff = web.post("/api/start").json()
            frustrated = web.post(
                "/api/turn", json={"token": handoff["token"], "text": "I am frustrated"}
            ).json()
            closed = web.post(
                "/api/turn", json={"token": frustrated["token"], "text": "yes please"}
            ).json()
            assert closed["record"]["close_reason"] == "human_review"
            from intake_agent.web.review_queue import ReviewQueue

            queue = ReviewQueue(SecretStr(url))
            (review,) = asyncio.run(queue.pending())
            assert review.reference in closed["replies"][0]
            assert asyncio.run(queue.resolve(review.reference))
            assert asyncio.run(queue.pending()) == []
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@needs_postgres
async def test_human_queue_survives_retry_resolution_and_expires_with_archive(table):
    from pathlib import Path

    from intake_agent.domain.handoff import review_reference
    from intake_agent.domain.intake_state import CloseReason, ConversationStatus
    from intake_agent.domain.record import ConversationRecord
    from intake_agent.web.postgres_stores import PostgresEventArchive
    from intake_agent.web.review_queue import ReviewQueue

    url = SecretStr(DATABASE_URL or "")
    store = PostgresEventArchive(url, SecretStr("test"), table=table)
    record = ConversationRecord.model_validate_json(
        await asyncio.to_thread(Path("public/demo/records/happy_path.json").read_bytes)
    )
    record.started_at = datetime.now(UTC)
    record.close_reason = CloseReason.HUMAN_REVIEW
    record.status = ConversationStatus.INCOMPLETE
    record.ticket = None
    await store.save(record)
    await store.save(record)
    queue = ReviewQueue(url, table=table)
    ref = review_reference(record.conversation_id)
    rows = await queue.pending()
    assert [r.reference for r in rows] == [ref]
    assert record.draft.description and record.draft.description not in rows[0].model_dump_json()
    assert await queue.resolve(ref)
    await store.save(record)
    assert await queue.pending() == []
    assert await queue.resolve(ref)  # safe to retry
    assert not await queue.resolve("REV-0000000000000000")
    async with await psycopg.AsyncConnection.connect(url.get_secret_value(), autocommit=True) as db:
        await db.execute(sql.SQL("UPDATE {} SET expires_at = now()").format(sql.Identifier(table)))
        assert await store.purge_expired() == 1
        check = await db.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(f"{table}_reviews"))
        )
        assert await check.fetchone() == (0,)
