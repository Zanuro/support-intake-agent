"""Postgres MemoryStore (TASK-024): the web demo's memory in Neon Postgres via Vercel, psycopg 3.

One row per (hashed key, conversation): `note` is the MemoryEntry as JSON. A write upserts the note
under each key, then deletes that key's notes beyond the retention (older than its maximum age,
counted back from the new note, or past the newest `keep`), all in one transaction. The table is
created on first use. A short-lived connection per call (serverless instances freeze between
requests), without prepared statements so Neon's pooled (PgBouncer) URL works. The connection URL
holds the password: it is never put in a message.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence

import psycopg
from psycopg import sql
from pydantic import JsonValue, SecretStr, TypeAdapter, ValidationError

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory.entries import Retention
from intake_agent.memory.port import MemoryBadDataError, MemoryUnavailableError

DEFAULT_TABLE = "intake_memory_notes"
DEFAULT_TIMEOUT_S = 5.0  # a Neon free-tier database that slept wakes in about a second
_TABLE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_NOTES = TypeAdapter(list[MemoryEntry])


class PostgresMemoryStore:
    def __init__(
        self,
        url: SecretStr,
        *,
        retention: Retention | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        table: str = DEFAULT_TABLE,
    ) -> None:
        if _TABLE_NAME.fullmatch(table) is None:
            raise ValueError(f"not a plain table name: {table!r}")
        self._url = url
        self._retention = retention or Retention()
        self._timeout_s = timeout_s
        self._table = sql.Identifier(table)
        self._table_ready = False

    async def recall(self, keys: Sequence[str]) -> list[MemoryEntry]:
        if not keys:
            return []
        query = sql.SQL(
            "SELECT note FROM {} WHERE key = ANY(%s) ORDER BY array_position(%s, key), "
            "closed_at DESC"
        ).format(self._table)
        notes = await self._run(lambda c: _notes(c, query, (list(keys), list(keys))))
        try:
            return _NOTES.validate_python(notes)
        except ValidationError as exc:
            message = f"stored notes are unreadable ({exc.error_count()} errors)"
            raise MemoryBadDataError(message) from exc

    async def remember(self, entry: MemoryEntry, keys: Sequence[str]) -> None:
        if not keys:
            return
        upsert = sql.SQL(
            "INSERT INTO {} AS saved (key, conversation_id, closed_at, note) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (key, conversation_id) DO UPDATE "
            "SET closed_at = EXCLUDED.closed_at, note = EXCLUDED.note || "
            "CASE WHEN saved.note ? 'issue' THEN jsonb_build_object('issue', saved.note->'issue') "
            "ELSE jsonb_build_object() END "
            # A submitted conversation's note is never replaced by one without its ticket (a
            # replayed close; TASK-075).
            "WHERE saved.note->>'ticket_id' IS NULL OR EXCLUDED.note->>'ticket_id' IS NOT NULL"
        ).format(self._table)
        prune = sql.SQL(
            "DELETE FROM {table} WHERE key = %s AND (closed_at < %s OR conversation_id IN ("
            "SELECT conversation_id FROM {table} WHERE key = %s "
            "ORDER BY closed_at DESC OFFSET %s))"
        ).format(table=self._table)
        oldest = entry.closed_at - self._retention.max_age
        note = entry.model_dump_json(exclude={"issue"})

        async def write(connection: psycopg.AsyncConnection) -> None:
            async with connection.transaction():
                for key in keys:
                    await connection.execute(
                        upsert, (key, entry.conversation_id, entry.closed_at, note)
                    )
                    await connection.execute(prune, (key, oldest, key, self._retention.keep))

        await self._run(write)

    async def _run[T](self, work: Callable[[psycopg.AsyncConnection], Awaitable[T]]) -> T:
        """`work` on a fresh connection (table created first if needed); every database failure
        becomes MemoryUnavailableError, without the URL."""
        try:
            async with asyncio.timeout(self._timeout_s):
                connection = await psycopg.AsyncConnection.connect(
                    self._url.get_secret_value(),
                    connect_timeout=max(1, round(self._timeout_s)),
                    prepare_threshold=None,  # PgBouncer (Neon's pooled URL) has no prepared stmts
                    autocommit=True,
                )
                async with connection:
                    if not self._table_ready:
                        await self._create_table(connection)
                    return await work(connection)
        except TimeoutError as exc:
            raise MemoryUnavailableError("memory database timed out") from exc
        except psycopg.Error as exc:
            raise MemoryUnavailableError(f"memory database failed: {_described(exc)}") from exc

    async def _create_table(self, connection: psycopg.AsyncConnection) -> None:
        await connection.execute(
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} ("
                "key text NOT NULL, conversation_id text NOT NULL, "
                "closed_at timestamptz NOT NULL, note jsonb NOT NULL, "
                "PRIMARY KEY (key, conversation_id))"
            ).format(self._table)
        )
        self._table_ready = True


async def _notes(
    connection: psycopg.AsyncConnection, query: sql.Composed, params: tuple[object, ...]
) -> list[JsonValue]:
    """The `note` column of every row (jsonb comes back parsed)."""
    cursor = await connection.execute(query, params)
    return [row[0] for row in await cursor.fetchall()]


def _described(error: psycopg.Error) -> str:
    """The error's class and SQLSTATE, never its text: a connection error repeats the host and may
    repeat the URL."""
    state = getattr(error, "sqlstate", None)
    return f"{type(error).__name__}" + (f" (SQLSTATE {state})" if state else "")
