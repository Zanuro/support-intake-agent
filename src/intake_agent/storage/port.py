"""ConversationRepository port: saves the whole record; called after every turn."""

from typing import Protocol

from intake_agent.domain.record import ConversationRecord


class StorageError(Exception):
    """The record could not be saved. Raised by every repository adapter on write failure."""


class ConversationRepository(Protocol):
    async def save(self, record: ConversationRecord) -> None:
        """Persist the whole record, replacing any earlier save. Raises StorageError."""
        ...
