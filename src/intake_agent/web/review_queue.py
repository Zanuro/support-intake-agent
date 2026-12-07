"""Private operator CLI for the demo. DATABASE_URL grants the operator database access."""

import argparse
import asyncio
import os
import sys
from datetime import datetime

import psycopg
from psycopg import sql
from pydantic import BaseModel, SecretStr

from intake_agent.domain.fields import Category, Urgency
from intake_agent.web.postgres_stores import _Database, _DatabaseError, _table


class Review(BaseModel):
    reference: str
    requested_at: datetime
    category: Category | None
    urgency: Urgency | None


class ReviewQueue:
    def __init__(self, url: SecretStr, *, table: str = "intake_conversation_events") -> None:
        self._archive = _table(table)
        self._name = f"{table}_reviews"
        self._reviews = _table(self._name)
        self._db = _Database(url, 5, [])

    async def pending(self) -> list[Review]:
        async def read(connection: psycopg.AsyncConnection) -> list[Review]:
            exists = await connection.execute("SELECT to_regclass(%s)", (self._name,))
            if await exists.fetchone() == (None,):
                return []
            rows = await connection.execute(
                sql.SQL(
                    "SELECT reference, requested_at, events->>'category', events->>'urgency' "
                    "FROM {} JOIN {} USING (archive_id) WHERE resolved_at IS NULL "
                    "AND expires_at > CURRENT_TIMESTAMP ORDER BY requested_at, reference"
                ).format(self._reviews, self._archive)
            )
            return [
                Review(reference=r, requested_at=t, category=c, urgency=u)
                for r, t, c, u in await rows.fetchall()
            ]

        return await self._db.run(read)

    async def resolve(self, reference: str) -> bool:
        async def update(connection: psycopg.AsyncConnection) -> bool:
            exists = await connection.execute("SELECT to_regclass(%s)", (self._name,))
            if await exists.fetchone() == (None,):
                return False
            result = await connection.execute(
                sql.SQL(
                    "UPDATE {} AS review SET resolved_at = "
                    "COALESCE(resolved_at, CURRENT_TIMESTAMP) "
                    "FROM {} AS archive WHERE archive.archive_id = review.archive_id "
                    "AND archive.expires_at > CURRENT_TIMESTAMP AND review.reference = %s"
                ).format(self._reviews, self._archive),
                (reference,),
            )
            return result.rowcount == 1

        return await self._db.run(update)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    commands.add_parser("resolve").add_argument("reference")
    args = parser.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        parser.error("Set DATABASE_URL for the operator's database role.")
    queue = ReviewQueue(SecretStr(url))
    try:
        if args.action == "list":
            for entry in asyncio.run(queue.pending()):
                print(entry.model_dump_json())
        elif not asyncio.run(queue.resolve(args.reference)):
            print("No active review with that reference.", file=sys.stderr)
            return 1
    except _DatabaseError as exc:
        print(f"Review queue unavailable: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
