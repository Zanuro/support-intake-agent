"""CustomerMemory (PRD 005): the one place that turns identifiers into store keys and store
failures into problems.

Keys are HMAC-SHA256 of `field:normalised value` with a server secret, so a store never holds a raw
order number or email (with only 10^6 order numbers, an unkeyed hash could be reversed by trying
them all). `recall` and `remember` never raise: a failing store is reported as a `MemoryProblem` and
the conversation carries on without memory.
"""

import hashlib
import hmac
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, SecretStr

from intake_agent.clock import Clock
from intake_agent.domain.memory import MemoryEntry, issue_line, memory_keys
from intake_agent.domain.record import ConversationRecord
from intake_agent.memory.entries import Retention
from intake_agent.memory.port import MemoryProblemKind, MemoryStore, MemoryStoreError

KEY_PREFIX = "intake:memory:"


class MemoryProblem(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: MemoryProblemKind
    message: str


class Recalled(BaseModel):
    entries: list[MemoryEntry] = []  # newest first, each earlier conversation once
    problem: MemoryProblem | None = None


def hashed_key(secret: SecretStr | str, identifier: str) -> str:
    """The store key for one identifier (`order_number:NG-123456`)."""
    key = secret.get_secret_value() if isinstance(secret, SecretStr) else secret
    digest = hmac.new(key.encode(), identifier.encode(), hashlib.sha256).hexdigest()
    return KEY_PREFIX + digest


def entry_for(record: ConversationRecord) -> MemoryEntry | None:
    """The note a closed conversation leaves; None when the customer gave no identifier."""
    if not memory_keys(record.draft):
        return None
    draft = record.draft
    summary = record.summary.summary if record.summary is not None else None
    return MemoryEntry(
        conversation_id=record.conversation_id,
        closed_at=record.ended_at or record.started_at,
        status=record.status,
        close_reason=record.close_reason,
        ticket_id=record.ticket.ticket_id if record.ticket is not None else None,
        category=draft.category,
        urgency=draft.urgency,
        issue=issue_line(draft.description, summary=summary, name=draft.customer_name),
        language=record.language,
        missing_fields=record.missing_fields,
    )


class CustomerMemory:
    def __init__(
        self,
        store: MemoryStore,
        *,
        secret: SecretStr | str,
        clock: Clock,
        retention: Retention | None = None,
    ) -> None:
        self._store = store
        self._secret = secret
        self._clock = clock
        self._retention = retention or Retention()

    @property
    def store(self) -> MemoryStore:
        return self._store

    async def recall(self, identifiers: Sequence[str], *, exclude: str) -> Recalled:
        """Earlier conversations filed under any of `identifiers` (from `memory_keys`), newest
        first, within the retention; never the conversation `exclude` (the current one)."""
        keys = [hashed_key(self._secret, identifier) for identifier in identifiers]
        try:
            notes = await self._store.recall(keys)
        except MemoryStoreError as exc:
            return Recalled(problem=_problem(exc))
        oldest = self._clock.now() - self._retention.max_age
        found: dict[str, MemoryEntry] = {}
        for note in notes:
            if note.conversation_id != exclude and note.closed_at >= oldest:
                found.setdefault(note.conversation_id, note)
        return Recalled(entries=sorted(found.values(), key=lambda n: n.closed_at, reverse=True))

    async def remember(self, record: ConversationRecord) -> MemoryProblem | None:
        """File the closed conversation's note under its identifiers (nothing without one)."""
        entry = entry_for(record)
        if entry is None:
            return None
        keys = [hashed_key(self._secret, identifier) for identifier in memory_keys(record.draft)]
        try:
            await self._store.remember(entry, keys)
        except MemoryStoreError as exc:
            return _problem(exc)
        return None


def _problem(error: MemoryStoreError) -> MemoryProblem:
    return MemoryProblem(kind=error.kind, message=str(error))
