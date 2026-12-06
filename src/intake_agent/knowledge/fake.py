"""Fake KnowledgeBase for tests: returns the given passages for any query (at most `k`), or raises
the given error, and records every search it receives."""

from collections.abc import Sequence

from intake_agent.knowledge.port import KnowledgeSearchError, Passage


class FakeKnowledgeBase:
    def __init__(
        self, passages: Sequence[Passage] = (), *, error: KnowledgeSearchError | None = None
    ) -> None:
        self._passages = list(passages)
        self._error = error
        self.queries: list[tuple[str, int]] = []

    def search(self, query: str, k: int) -> list[Passage]:
        self.queries.append((query, k))
        if self._error is not None:
            raise self._error
        return self._passages[:k]
