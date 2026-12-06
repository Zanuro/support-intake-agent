"""MemoryStore port (PRD 005): notes of earlier conversations, filed under hashed keys.

Adapters only ever see keys already hashed by `CustomerMemory`. Every adapter raises one of the two
errors below and nothing else, so the caller can record the failure and carry on without memory.
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Protocol

from intake_agent.domain.memory import MemoryEntry


class MemoryProblemKind(StrEnum):
    """`errors[]` kinds (stage `memory`)."""

    UNAVAILABLE = "memory_unavailable"  # the store can't be reached, timed out or refused
    BAD_DATA = "memory_bad_data"  # the store answered with something that isn't a note


class MemoryStoreError(Exception):
    """A memory store failed; `kind` says how."""

    kind: MemoryProblemKind = MemoryProblemKind.UNAVAILABLE


class MemoryUnavailableError(MemoryStoreError):
    kind = MemoryProblemKind.UNAVAILABLE


class MemoryBadDataError(MemoryStoreError):
    kind = MemoryProblemKind.BAD_DATA


class MemorySettingsError(ValueError):
    """Memory is switched on but can't be built from the settings; the message names the fix."""


class MemoryStore(Protocol):
    async def recall(self, keys: Sequence[str]) -> list[MemoryEntry]:
        """The notes filed under any of `keys` (each key's newest first). Raises
        MemoryStoreError."""
        ...

    async def remember(self, entry: MemoryEntry, keys: Sequence[str]) -> None:
        """File `entry` under each key, keeping the newest notes within the store's retention.
        Unreadable notes under a key are replaced by the new one, then MemoryBadDataError says so.
        Raises MemoryStoreError."""
        ...
