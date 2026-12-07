"""The web's operational stores in Postgres (TASK-033), in the same Neon database as memory:
rate-limit counters shared by every serverless instance, and daily aggregate counters (stats).

Like the memory store (TASK-024): a short-lived connection per call (instances freeze between
requests), no prepared statements (Neon's pooled URL), tables created on first use, and a failure
message with the error class and SQLSTATE only: the URL holds the password.
"""

import asyncio
import hmac
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import date, datetime, timedelta

import psycopg
from psycopg import sql
from pydantic import SecretStr

from intake_agent.domain.handoff import review_reference
from intake_agent.domain.intake_state import CloseReason
from intake_agent.domain.record import ConversationRecord
from intake_agent.storage.archive import private_record
from intake_agent.storage.port import StorageError
from intake_agent.web.ratelimit import DEFAULT_TIMEOUT_S, Counter, RateLimitStoreError
from intake_agent.web.stats import MetricCount, StatsStoreError

RATE_LIMIT_TABLE = "intake_rate_limits"
STATS_TABLE = "intake_stats_daily"
STATS_KEEP_DAYS = 90
_TABLE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")


class _DatabaseError(Exception):
    """A failed call, described without the URL."""


def _table(name: str) -> sql.Identifier:
    if _TABLE_NAME.fullmatch(name) is None:
        raise ValueError(f"not a plain table name: {name!r}")
    return sql.Identifier(name)


class _Database:
    """A fresh connection per call; `schema` runs on the instance's first call."""

    def __init__(self, url: SecretStr, timeout_s: float, schema: Sequence[sql.Composed]) -> None:
        self._url = url
        self._timeout_s = timeout_s
        self._schema = schema
        self._ready = False

    async def run[T](self, work: Callable[[psycopg.AsyncConnection], Awaitable[T]]) -> T:
        try:
            async with asyncio.timeout(self._timeout_s):
                connection = await psycopg.AsyncConnection.connect(
                    self._url.get_secret_value(),
                    connect_timeout=max(1, round(self._timeout_s)),
                    prepare_threshold=None,  # PgBouncer (Neon's pooled URL) has no prepared stmts
                    autocommit=True,
                )
                async with connection:
                    if not self._ready:
                        for statement in self._schema:
                            await connection.execute(statement)
                        self._ready = True
                    return await work(connection)
        except TimeoutError as exc:
            raise _DatabaseError("database timed out") from exc
        except psycopg.Error as exc:
            raise _DatabaseError(f"database failed: {_described(exc)}") from exc


class PostgresRateLimitStore:
    """`(key, count, expires_at)`: one row per client hash and window. One statement per request
    prunes expired windows and upserts the counters (`INSERT … ON CONFLICT DO UPDATE … RETURNING`),
    so concurrent requests on any instance never lose a count."""

    def __init__(
        self, url: SecretStr, *, timeout_s: float = DEFAULT_TIMEOUT_S, table: str = RATE_LIMIT_TABLE
    ) -> None:
        self._table = _table(table)
        schema = [
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} (key text PRIMARY KEY, count integer NOT NULL, "
                "expires_at timestamptz NOT NULL)"
            ).format(self._table),
            sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (expires_at)").format(
                sql.Identifier(f"{table}_expiry"), self._table
            ),
        ]
        self._db = _Database(url, timeout_s, schema)

    async def increment(self, counters: Sequence[Counter], now: datetime) -> list[int]:
        if not counters:
            return []
        ordered = sorted(counters, key=lambda c: c.key)  # one lock order: no deadlock between rows
        values = sql.SQL(", ").join(sql.SQL("(%s, 1, %s)") for _ in ordered)
        query = sql.SQL(
            "WITH pruned AS (DELETE FROM {table} WHERE expires_at <= %s) "
            "INSERT INTO {table} (key, count, expires_at) VALUES {values} "
            "ON CONFLICT (key) DO UPDATE SET count = {table}.count + 1 RETURNING key, count"
        ).format(table=self._table, values=values)
        params: list[object] = [now]
        for counter in ordered:
            params += [counter.key, counter.expires_at]

        async def upsert(connection: psycopg.AsyncConnection) -> dict[str, int]:
            cursor = await connection.execute(query, params)
            return {str(key): int(count) for key, count in await cursor.fetchall()}

        try:
            counts = await self._db.run(upsert)
        except _DatabaseError as exc:
            raise RateLimitStoreError(f"rate limit {exc}") from exc
        return [counts[counter.key] for counter in counters]


class PostgresStatsStore:
    """`(day, metric, count)`: one row per UTC day and metric name (code-defined names only, never
    customer data). A write adds one request's counts in one upsert and drops days older than
    `keep_days` in the same statement."""

    def __init__(
        self,
        url: SecretStr,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        table: str = STATS_TABLE,
        keep_days: int = STATS_KEEP_DAYS,
    ) -> None:
        self._table = _table(table)
        self._keep_days = keep_days
        schema = [
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} (day date NOT NULL, metric text NOT NULL, "
                "count bigint NOT NULL, PRIMARY KEY (day, metric))"
            ).format(self._table)
        ]
        self._db = _Database(url, timeout_s, schema)

    async def add(self, day: date, counts: Mapping[str, int]) -> None:
        if not counts:
            return
        names = sorted(counts)  # one lock order: no deadlock between rows
        values = sql.SQL(", ").join(sql.SQL("(%s, %s, %s)") for _ in names)
        query = sql.SQL(
            "WITH pruned AS (DELETE FROM {table} WHERE day < %s) "
            "INSERT INTO {table} (day, metric, count) VALUES {values} "
            "ON CONFLICT (day, metric) DO UPDATE SET count = {table}.count + EXCLUDED.count"
        ).format(table=self._table, values=values)
        params: list[object] = [date.fromordinal(day.toordinal() - self._keep_days)]
        for name in names:
            params += [day, name, counts[name]]

        async def upsert(connection: psycopg.AsyncConnection) -> None:
            await connection.execute(query, params)

        try:
            await self._db.run(upsert)
        except _DatabaseError as exc:
            raise StatsStoreError(f"stats {exc}") from exc

    async def read(self, since: date) -> list[MetricCount]:
        query = sql.SQL(
            "SELECT day, metric, count FROM {} WHERE day >= %s ORDER BY day DESC, metric"
        ).format(self._table)

        async def select(connection: psycopg.AsyncConnection) -> list[MetricCount]:
            cursor = await connection.execute(query, (since,))
            return [
                MetricCount(day=day, metric=str(name), count=int(count))
                for day, name, count in await cursor.fetchall()
            ]

        try:
            return await self._db.run(select)
        except _DatabaseError as exc:
            raise StatsStoreError(f"stats {exc}") from exc


def _described(error: psycopg.Error) -> str:
    """The error's class and SQLSTATE, never its text: a connection error repeats the host and may
    repeat the URL."""
    state = getattr(error, "sqlstate", None)
    return f"{type(error).__name__}" + (f" (SQLSTATE {state})" if state else "")


EVENT_RETENTION_DAYS = 90


class PostgresEventArchive:
    """An archive of validated, structured events. The full record never enters SQL."""

    def __init__(
        self,
        url: SecretStr,
        secret: SecretStr,
        *,
        table: str = "intake_conversation_events",
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self._table = _table(table)
        self._secret = secret
        self._reviews = _table(f"{table}_reviews")
        schema = [
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} (archive_id text PRIMARY KEY, "
                "expires_at timestamptz NOT NULL, events jsonb NOT NULL)"
            ).format(self._table),
            sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (expires_at)").format(
                _table(f"{table}_expiry"), self._table
            ),
            sql.SQL(
                "CREATE TABLE IF NOT EXISTS {} (reference text PRIMARY KEY, "
                "archive_id text UNIQUE NOT NULL REFERENCES {}(archive_id) ON DELETE CASCADE, "
                "requested_at timestamptz NOT NULL, resolved_at timestamptz)"
            ).format(self._reviews, self._table),
        ]
        self._db = _Database(url, timeout_s, schema)

    async def save(self, record: ConversationRecord) -> str:
        key = hmac.digest(
            self._secret.get_secret_value().encode(),
            f"nimbus-event-archive:{record.conversation_id}".encode(),
            "sha256",
        ).hex()
        expires = record.started_at + timedelta(days=EVENT_RETENTION_DAYS)
        events = private_record(record)
        statement = sql.SQL(
            "INSERT INTO {} AS saved (archive_id, expires_at, events) "
            "SELECT %s, %s, %s::jsonb WHERE %s > CURRENT_TIMESTAMP "
            "ON CONFLICT (archive_id) DO UPDATE SET events = EXCLUDED.events "
            "WHERE (saved.events->>'status' = 'in_progress' "
            "OR saved.events->>'status' = EXCLUDED.events->>'status') "
            "AND (saved.events->>'close_reason' IS NULL OR "
            "saved.events->>'close_reason' = EXCLUDED.events->>'close_reason') "
            "AND (EXCLUDED.events->'turns') @> (saved.events->'turns') "
            "AND (EXCLUDED.events->'field_events') @> (saved.events->'field_events') "
            "AND (EXCLUDED.events->'error_stages') @> (saved.events->'error_stages') "
            "AND ((saved.events->>'summarised')::boolean = false "
            "OR (EXCLUDED.events->>'summarised')::boolean) RETURNING events"
        ).format(self._table)

        async def write(connection: psycopg.AsyncConnection) -> bool:
            async with connection.transaction():
                cursor = await connection.execute(
                    statement, (key, expires, events.model_dump_json(), expires)
                )
                stored = await cursor.fetchone()
                if stored is None or stored[0] != events.model_dump(mode="json"):
                    return False
                if record.close_reason is CloseReason.HUMAN_REVIEW:
                    await connection.execute(
                        sql.SQL(
                            "INSERT INTO {} (reference, archive_id, requested_at) "
                            "VALUES (%s, %s, %s) "
                            "ON CONFLICT (archive_id) DO NOTHING"
                        ).format(self._reviews),
                        (
                            review_reference(record.conversation_id),
                            key,
                            record.turns[-1].at if record.turns else record.started_at,
                        ),
                    )
                return True

        try:
            saved = await self._db.run(write)
        except _DatabaseError as exc:
            raise StorageError(f"event archive {exc}") from exc
        if not saved:
            raise StorageError("Event archive refused an expired, stale or conflicting update.")
        return "postgres-events"

    async def purge_expired(self) -> int:
        async def purge(connection: psycopg.AsyncConnection) -> int:
            cursor = await connection.execute(
                sql.SQL("DELETE FROM {} WHERE expires_at <= CURRENT_TIMESTAMP").format(self._table)
            )
            return cursor.rowcount

        try:
            return await self._db.run(purge)
        except _DatabaseError as exc:
            raise StorageError(f"event archive cleanup {exc}") from exc
