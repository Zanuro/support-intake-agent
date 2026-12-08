"""BM25 retrieval over the knowledge base, in pure Python (PRD 004, ADR-K).

Each `##` section of an article is one chunk; the article's title and tags are added to every chunk
of the article (`TITLE_BOOST` times), so a question naming the topic finds the right article even
when the section doesn't repeat it. Words are lowercased, stopwords dropped and suffixes stripped
(`stem`), so "refunded" matches "refunds". The index is built once, in the constructor; a search
is a dictionary walk over a few dozen chunks. Deterministic: the same articles and query always
give the same passages and scores. No vendor call, no dependency: it runs on the serverless demo
too.
"""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from intake_agent.domain.language import Language, detect_language
from intake_agent.knowledge.articles import Article
from intake_agent.knowledge.port import Passage

# Okapi BM25 defaults: term-frequency saturation and length normalisation.
K1 = 1.2
B = 0.75
TITLE_BOOST = 2  # title and tag words count this many times in each chunk of the article
# Single-word topics have less evidence than full questions ("warranty" scores about 3.4).
MIN_SCORE = 4.0
SINGLE_TOPIC_FLOOR = 3.3
MIN_STEM_LENGTH = 3

_STOPWORD_LINES = (
    "a about after again all also am an and any are as at be been before being both but by",
    "can could d did do does doing dont during each else for from get got had has have",
    "having he her here hers him his how i if im in into is it its ive just know ll m me",
    "might mine more most much must my no nor not now of on once only or other our ours out",
    "over own please re s same shall she should so some still such t than thank thanks that",
    "the their theirs them then there these they this those through to too under until up us",
    "ve very was we were what when where which while who whom why will with would yes you",
    "your yours hi hello hey ok okay whats thats theres hasnt havent isnt arent wasnt werent",
    "didnt doesnt cant wont couldnt wouldnt shouldnt youre like want need tell help",
)
STOPWORDS = frozenset(word for line in _STOPWORD_LINES for word in line.split())
RIGHT_QUOTE = "\u2019"  # typographic apostrophe, as in "I\u2019m"
_WORD = re.compile(r"[a-z0-9]+")
_PLURAL_ES = ("sses", "xes", "ches", "shes", "zes")
_NOT_PLURAL = ("ss", "us", "is")
_SUFFIXES = ("ing", "ed", "er", "ly", "y")


def stem(word: str) -> str:
    """A light suffix stripper: plurals first, then -ing / -ed / -er / -ly / -y as long as a stem of
    3+ letters stays, a doubled final consonant undoubled, a final -e dropped. Crude on purpose:
    it only has to map the forms of one word to the same key."""
    if len(word) <= MIN_STEM_LENGTH:
        return word
    if word.endswith("ies"):
        word = word[:-3] + "y"
    elif word.endswith(_PLURAL_ES):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(_NOT_PLURAL):
        word = word[:-1]
    stripped = True
    while stripped:
        stripped = False
        for suffix in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM_LENGTH:
                word = _undouble(word[: -len(suffix)])
                stripped = True
                break
    if word.endswith("e") and len(word) > MIN_STEM_LENGTH:
        word = word[:-1]
    return word


def _undouble(word: str) -> str:
    """'shipp' → 'ship', 'zipp' → 'zip' (but 'fill', 'pass' stay)."""
    if len(word) > MIN_STEM_LENGTH and word[-1] == word[-2] and word[-1] not in "aeioulsz":
        return word[:-1]
    return word


def tokens(text: str) -> list[str]:
    """Search keys of `text`: lowercase words without apostrophes, stopwords dropped, stemmed."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    # Matching prices is a different policy from refunding an item's price. Keep that
    # intent together in queries and sources so either wording finds an actual policy.
    plain = re.sub(
        r"\b(?:price[ -]match(?:ing|es)?|match(?:ing)? (?:competitors?'? )?prices?)\b",
        "pricematch",
        plain,
        flags=re.I,
    )
    words = _WORD.findall(plain.lower().replace("'", "").replace(RIGHT_QUOTE, ""))
    return [stem(word) for word in words if word not in STOPWORDS]


@dataclass(frozen=True)
class _Chunk:
    article: Article
    section: str
    text: str
    terms: Counter[str]
    length: int


class BM25KnowledgeBase:
    """`KnowledgeBase` adapter: Okapi BM25 over the articles' sections."""

    def __init__(self, articles: Sequence[Article], *, min_score: float = MIN_SCORE) -> None:
        self._min_score = min_score
        self._chunks = [
            _chunk(article, s.heading, s.text) for article in articles for s in article.sections
        ]
        count = len(self._chunks)
        self._average_length = sum(chunk.length for chunk in self._chunks) / count if count else 0.0
        document_frequency: Counter[str] = Counter()
        for chunk in self._chunks:
            document_frequency.update(chunk.terms.keys())
        self._idf = {term: _idf(count, df) for term, df in document_frequency.items()}

    def search(self, query: str, k: int) -> list[Passage]:
        query_terms = set(tokens(query))
        terms = query_terms & self._idf.keys()
        if not terms:
            return []
        # The articles are English: in a Spanish or Portuguese question the words the index never
        # saw are just untranslated, so "¿qué cubre la garantía?" counts as the one word "garantía"
        # and gets the one-word floor. In English an unknown word is a sign of an off-topic
        # question, so it still counts (TASK-050).
        topic = terms if detect_language(query) in (Language.ES, Language.PT) else query_terms
        floor = (
            min(SINGLE_TOPIC_FLOOR, self._min_score)
            if len(topic) == 1 and self._min_score == MIN_SCORE
            else self._min_score
        )
        scored = [(self._score(chunk, terms), index) for index, chunk in enumerate(self._chunks)]
        ranked = sorted((pair for pair in scored if pair[0] >= floor), key=lambda p: (-p[0], p[1]))
        passages: list[Passage] = []
        counts: Counter[str] = Counter()
        for score, index in ranked:
            chunk = self._chunks[index]
            if len(passages) >= k:
                break
            if k >= 3 and counts[chunk.article.id] >= 2:
                continue
            passages.append(self._passage(chunk, score))
            counts[chunk.article.id] += 1
        return passages

    def _score(self, chunk: _Chunk, terms: set[str]) -> float:
        norm = K1 * (1 - B + B * chunk.length / self._average_length)
        return sum(
            self._idf[term] * chunk.terms[term] * (K1 + 1) / (chunk.terms[term] + norm)
            for term in terms
            if term in chunk.terms
        )

    @staticmethod
    def _passage(chunk: _Chunk, score: float) -> Passage:
        return Passage(
            article_id=chunk.article.id,
            title=chunk.article.title,
            titles=chunk.article.titles,
            facts=chunk.article.facts,
            section=chunk.section,
            text=chunk.text,
            score=round(score, 3),
        )


def _idf(chunks: int, containing: int) -> float:
    """Okapi BM25's inverse document frequency (never negative)."""
    return math.log(1 + (chunks - containing + 0.5) / (containing + 0.5))


def _chunk(article: Article, heading: str, text: str) -> _Chunk:
    topic = tokens(" ".join([article.title, *article.tags])) * TITLE_BOOST
    terms = Counter(tokens(f"{heading} {text}") + topic)
    return _Chunk(article, heading, text, terms, sum(terms.values()))
