"""What every memory adapter does with the notes under one key: read, add one, keep the newest."""

from collections.abc import Sequence
from datetime import timedelta

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory.port import MemoryBadDataError

_NOTES = TypeAdapter(list[MemoryEntry])


class Retention(BaseModel):
    """How much memory is kept: at most `keep` notes per key, none older than `max_age`."""

    model_config = ConfigDict(frozen=True)

    keep: int = Field(default=5, ge=1)
    max_age: timedelta = timedelta(days=30)


def decode_notes(text: str | bytes) -> list[MemoryEntry]:
    """The notes stored under one key. Raises MemoryBadDataError when it isn't a list of notes."""
    try:
        return _NOTES.validate_json(text)
    except ValidationError as exc:
        raise MemoryBadDataError(
            f"stored notes are unreadable ({exc.error_count()} errors)"
        ) from exc


def encode_notes(notes: Sequence[MemoryEntry]) -> str:
    return _NOTES.dump_json(list(notes)).decode()


def with_note(
    notes: Sequence[MemoryEntry], entry: MemoryEntry, retention: Retention
) -> list[MemoryEntry]:
    """`entry` first, then the older notes of other conversations that are still within the
    retention (age counted back from the new note). A submitted conversation's note is kept over
    a later one without its ticket."""
    if any(
        n.conversation_id == entry.conversation_id and n.ticket_id and not entry.ticket_id
        for n in notes
    ):
        # A replayed close of a conversation whose ticket was submitted (an old token sent to
        # /api/end) never turns its note into an unfinished one (TASK-075).
        return list(notes)
    oldest = entry.closed_at - retention.max_age
    kept = [
        n for n in notes if n.conversation_id != entry.conversation_id and n.closed_at >= oldest
    ]
    newest_first = sorted([entry, *kept], key=lambda n: n.closed_at, reverse=True)
    return newest_first[: retention.keep]
