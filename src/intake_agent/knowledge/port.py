"""KnowledgeBase port: what the agent needs from the shop's knowledge base. No vendor imports.

The BM25 adapter (`bm25.py`) is the only one today; an embedding retriever would be another adapter
behind the same Protocol (README → Potential improvements).
"""

from typing import Protocol

from pydantic import BaseModel, ConfigDict

from intake_agent.knowledge.facts import Fact


class Passage(BaseModel):
    """One retrieved chunk: a `##` section of an article, with the article it comes from."""

    model_config = ConfigDict(frozen=True)

    article_id: str
    title: str
    titles: tuple[str, ...] = ()  # the title in Spanish / Portuguese, for citations (TASK-051)
    facts: tuple[Fact, ...] = ()  # the article's numbers per case, to check answers (TASK-055)
    section: str  # the section heading; "" for the article's opening paragraph
    text: str
    score: float  # retrieval score (BM25: unbounded, higher is better)


class KnowledgeBase(Protocol):
    def search(self, query: str, k: int) -> list[Passage]:
        """The best passages for `query`, best first, at most `k`; empty when nothing matches
        well enough (the caller says it doesn't know instead of guessing)."""
        ...


class NoKnowledge:
    """A knowledge base without articles: every search finds nothing (the agent's default when it
    is given none; the model then says it doesn't have that information)."""

    def search(self, query: str, k: int) -> list[Passage]:
        return []


class KnowledgeBaseError(Exception):
    """The knowledge base can't be used. Raised at startup for a broken folder or article (the
    message names the file and the problem) or by a retriever that fails mid-conversation."""


class KnowledgeSearchError(KnowledgeBaseError):
    """A search failed at runtime (e.g. a remote retriever is down); the turn goes on without it."""
