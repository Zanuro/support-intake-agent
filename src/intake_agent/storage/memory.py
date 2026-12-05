"""In-memory ConversationRepository: the Fake used by unit tests."""

from intake_agent.domain.record import ConversationRecord
from intake_agent.storage.port import StorageError


class InMemoryConversationRepository:
    """Keeps a copy of each saved record. With `fail_with`, every save raises that error."""

    def __init__(self, fail_with: StorageError | None = None) -> None:
        self._records: dict[str, ConversationRecord] = {}
        self._fail_with = fail_with

    async def save(self, record: ConversationRecord) -> str:
        if self._fail_with is not None:
            raise self._fail_with
        self._records[record.conversation_id] = record.model_copy(deep=True)
        return f"memory:{record.conversation_id}"

    def get(self, conversation_id: str) -> ConversationRecord:
        return self._records[conversation_id]
