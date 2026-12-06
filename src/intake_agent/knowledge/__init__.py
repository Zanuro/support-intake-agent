"""The shop's knowledge base (PRD 004): articles on disk, a KnowledgeBase port, BM25 retrieval."""

from intake_agent.knowledge.articles import Article, Section, load_articles, parse_article
from intake_agent.knowledge.bm25 import BM25KnowledgeBase
from intake_agent.knowledge.port import (
    KnowledgeBase,
    KnowledgeBaseError,
    KnowledgeSearchError,
    NoKnowledge,
    Passage,
)

__all__ = [
    "Article",
    "BM25KnowledgeBase",
    "KnowledgeBase",
    "KnowledgeBaseError",
    "KnowledgeSearchError",
    "NoKnowledge",
    "Passage",
    "Section",
    "load_articles",
    "parse_article",
]
