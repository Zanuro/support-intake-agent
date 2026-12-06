"""The web's operational stores in Postgres (TASK-033), in the same Neon database as memory:
rate-limit counters shared by every serverless instance.

Like the memory store (TASK-024): a short-lived connection per call (instances freeze between
requests), no prepared statements (Neon's pooled URL), tables created on first use, and a failure
message with the error class and SQLSTATE only: the URL holds the password.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime

import psycopg
from psycopg import sql
from pydantic import SecretStr

from intake_agent.web.ratelimit import DEFAULT_TIMEOUT_S, Counter, RateLimitStoreError

RATE_LIMIT_TABLE = "intake_rate_limits"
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


def _described(error: psycopg.Error) -> str:
    """The error's class and SQLSTATE, never its text: a connection error repeats the host and may
    repeat the URL."""
    state = getattr(error, "sqlstate", None)
    return f"{type(error).__name__}" + (f" (SQLSTATE {state})" if state else "")
