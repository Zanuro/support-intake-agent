"""PostgresMemoryStore (TASK-024): the web demo's memory in Postgres (Neon via Vercel), psycopg 3.

The store tests need a real Postgres: `make test-postgres` starts one in Docker and sets
INTAKE_TEST_DATABASE_URL; without it they are skipped. The failure tests (unreachable server, bad
URL) need no database and always run.
"""

import os
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory import MemoryBadDataError, MemoryUnavailableError, Retention
from intake_agent.memory.postgres import PostgresMemoryStore

DATABASE_URL = os.environ.get("INTAKE_TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(
    DATABASE_URL is None, reason="no INTAKE_TEST_DATABASE_URL (run `make test-postgres`)"
)

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
KEY = "intake:memory:" + "a" * 64
OTHER = "intake:memory:" + "b" * 64


def note(conversation_id="c-1", closed_at=NOW, issue=""):
    return MemoryEntry(
        conversation_id=conversation_id,
        closed_at=closed_at,
        status="complete",
        ticket_id="TKT-2H5MV2",
        issue=issue,
    )


@pytest.fixture
def table():
    """A fresh table per test, dropped afterwards."""
    name = f"intake_memory_test_{uuid.uuid4().hex[:12]}"
    yield name
    with psycopg.connect(DATABASE_URL or "", autocommit=True) as connection:
        connection.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))


def store(table, retention=None):
    return PostgresMemoryStore(
        SecretStr(DATABASE_URL or ""), retention=retention or Retention(), table=table
    )


@needs_postgres
async def test_a_remembered_note_is_recalled_and_the_table_is_created_on_first_use(table):
    await store(table).remember(note(), [KEY, OTHER])

    assert await store(table).recall([KEY]) == [note()]
    assert await store(table).recall([OTHER]) == [note()]
    assert await store(table).recall(["intake:memory:" + "c" * 64]) == []


@needs_postgres
async def test_recall_before_anything_was_remembered_finds_nothing(table):
    assert await store(table).recall([KEY]) == []


@needs_postgres
async def test_notes_of_each_key_come_newest_first(table):
    older = note("c-1", NOW - timedelta(days=2))
    newer = note("c-2", NOW)

    await store(table).remember(older, [KEY])
    await store(table).remember(newer, [KEY])

    assert await store(table).recall([KEY]) == [newer, older]


@needs_postgres
async def test_remembering_the_same_conversation_again_replaces_its_note(table):
    from intake_agent.domain.fields import Urgency

    await store(table).remember(note().model_copy(update={"urgency": Urgency.HIGH}), [KEY])
    await store(table).remember(note().model_copy(update={"urgency": Urgency.MEDIUM}), [KEY])

    assert [n.urgency for n in await store(table).recall([KEY])] == [Urgency.MEDIUM]


@needs_postgres
async def test_only_the_newest_notes_within_the_retention_are_kept(table):
    retention = Retention(keep=2, max_age=timedelta(days=30))
    for i, days_ago in enumerate([40, 3, 2, 1]):
        await store(table, retention).remember(
            note(f"c-{i}", NOW - timedelta(days=days_ago)), [KEY]
        )

    kept = await store(table, retention).recall([KEY])

    assert [n.conversation_id for n in kept] == ["c-3", "c-2"]
    with psycopg.connect(DATABASE_URL or "") as connection:
        rows = connection.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        ).fetchone()
    assert rows == (2,)  # older notes are deleted, not just hidden


@needs_postgres
async def test_the_table_holds_hashed_keys_and_notes_only(table):
    await store(table).remember(note(), [KEY])

    with psycopg.connect(DATABASE_URL or "") as connection:
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s "
            "ORDER BY ordinal_position",
            (table,),
        ).fetchall()
    assert [c[0] for c in columns] == ["key", "conversation_id", "closed_at", "note"]


@needs_postgres
async def test_an_unreadable_note_is_bad_data_not_a_crash(table):
    await store(table).remember(note(), [KEY])
    with psycopg.connect(DATABASE_URL or "", autocommit=True) as connection:
        connection.execute(
            sql.SQL("UPDATE {} SET note = '{{\"nonsense\": 1}}'").format(sql.Identifier(table))
        )

    with pytest.raises(MemoryBadDataError):
        await store(table).recall([KEY])


async def test_an_unreachable_database_is_unavailable_and_the_password_is_never_shown():
    url = "postgresql://intake:sup3r-secret-pw@127.0.0.1:1/memory"
    unreachable = PostgresMemoryStore(SecretStr(url), timeout_s=1.0)

    with pytest.raises(MemoryUnavailableError) as raised:
        await unreachable.recall([KEY])
    with pytest.raises(MemoryUnavailableError):
        await unreachable.remember(note(), [KEY])

    assert "sup3r-secret-pw" not in str(raised.value)


async def test_nothing_to_look_up_needs_no_database():
    nowhere = PostgresMemoryStore(SecretStr("postgresql://x:y@127.0.0.1:1/z"), timeout_s=1.0)

    assert await nowhere.recall([]) == []
    await nowhere.remember(note(), [])


def test_the_table_name_cannot_carry_sql():
    with pytest.raises(ValueError, match="table"):
        PostgresMemoryStore(SecretStr("postgresql://x"), table="notes; DROP TABLE users")


@needs_postgres
async def test_db_recall_note_does_not_persist_free_text(table):
    private = "Avery Smith, 32 Maple Road, +1 555 0100"
    await store(table).remember(note(issue=private), [KEY])
    with psycopg.connect(DATABASE_URL or "") as db:
        row = db.execute(sql.SQL("SELECT note FROM {}").format(sql.Identifier(table))).fetchone()
        assert row is not None
        doc = row[0]
    assert "issue" not in doc and private not in str(doc)
    assert (await store(table).recall([KEY]))[0].issue == ""


@needs_postgres
async def test_existing_note_keeps_its_original_excerpt_on_read_and_retry(table):
    existing = note(issue="Original synthetic issue excerpt")
    dbstore = store(table)
    await dbstore.remember(existing, [KEY])
    with psycopg.connect(DATABASE_URL or "", autocommit=True) as db:
        db.execute(
            sql.SQL("UPDATE {} SET note = %s::jsonb").format(sql.Identifier(table)),
            (existing.model_dump_json(),),
        )
    assert await dbstore.recall([KEY]) == [existing]
    await dbstore.remember(existing.model_copy(update={"issue": "Should not replace it"}), [KEY])
    assert await dbstore.recall([KEY]) == [existing]


@needs_postgres
async def test_a_replayed_close_never_replaces_a_submitted_note(table):
    """An old token sent to /api/end after the ticket was submitted closes the same conversation
    again without its ticket; the submitted note stays (TASK-075)."""
    submitted = note()
    replayed = MemoryEntry(
        conversation_id="c-1", closed_at=NOW + timedelta(seconds=5), status="abandoned"
    )
    await store(table).remember(submitted, [KEY])
    await store(table).remember(replayed, [KEY])

    assert await store(table).recall([KEY]) == [submitted]
