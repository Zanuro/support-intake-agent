"""In-memory MemoryStore: the Fake used by unit tests and by scenario runs."""

from collections.abc import Sequence

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory.entries import Retention, with_note
from intake_agent.memory.port import MemoryStoreError


class InMemoryMemoryStore:
    """Keeps the notes in a dict. With `fail_with`, every call raises that error."""

    def __init__(
        self, retention: Retention | None = None, fail_with: MemoryStoreError | None = None
    ) -> None:
        self._retention = retention or Retention()
        self._fail_with = fail_with
        self._notes: dict[str, list[MemoryEntry]] = {}

    @property
    def keys(self) -> list[str]:
        """The keys notes are filed under (tests check they are hashed)."""
        return list(self._notes)

    async def recall(self, keys: Sequence[str]) -> list[MemoryEntry]:
        self._fail()
        return [note for key in keys for note in self._notes.get(key, [])]

    async def remember(self, entry: MemoryEntry, keys: Sequence[str]) -> None:
        self._fail()
        for key in keys:
            self._notes[key] = with_note(self._notes.get(key, []), entry, self._retention)

    def _fail(self) -> None:
        if self._fail_with is not None:
            raise self._fail_with
