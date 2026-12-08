"""The provided knowledge base on disk: one markdown article per file with a small front matter.

    ---
    id: refund-policy
    title: Refund policy
    category: return_refund
    tags: [refund, money back]
    titles: [Política de reembolso, Política de reembolsos]
    facts: [3 business days = inspect, inspection; 5 to 10 business days = bank, banks]
    ---
    # Refund policy
    Opening paragraph.
    ## A section heading
    Plain facts.

`parse_article` is pure; `load_articles` reads a folder. Anything unusable raises
KnowledgeBaseError naming the file and the problem, so a broken article stops startup.
"""

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import Category
from intake_agent.knowledge.facts import Fact, fold
from intake_agent.knowledge.numbers import quantities
from intake_agent.knowledge.port import KnowledgeBaseError


class Section(BaseModel):
    model_config = ConfigDict(frozen=True)

    heading: str  # "" for the opening paragraph
    text: str


class Article(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    category: Category
    tags: tuple[str, ...]
    # The title as a Spanish or Portuguese reply names it ("Política de garantía"); optional
    # `titles: [...]` front matter, used to recognise a citation (TASK-051).
    titles: tuple[str, ...] = ()
    # Numbers that depend on a case ("Boots: 1 year"), with the case's words in each language;
    # optional `facts: [...]` front matter, used to check policy answers (TASK-055).
    facts: tuple[Fact, ...] = ()
    sections: tuple[Section, ...]


FENCE = "---"
REQUIRED_KEYS = ("id", "title", "category", "tags")
_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_article(text: str, *, source: str) -> Article:
    """The article in `text` (read from `source`, named in errors). Raises KnowledgeBaseError."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != FENCE:
        raise _broken(source, f"no front matter (the file must start with a {FENCE} line)")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == FENCE)
    except StopIteration:
        raise _broken(source, f"front matter not closed (no second {FENCE} line)") from None
    meta = _front_matter(lines[1:end], source)
    if missing := [key for key in REQUIRED_KEYS if key not in meta]:
        raise _broken(source, f"front matter missing {', '.join(map(repr, missing))}")
    if not _ID.match(meta["id"]):
        raise _broken(source, f"id {meta['id']!r} must be lowercase words joined by '-'")
    try:
        category = Category(meta["category"])
    except ValueError:
        allowed = ", ".join(Category)
        raise _broken(
            source, f"unknown category {meta['category']!r} (one of: {allowed})"
        ) from None
    sections = _sections(lines[end + 1 :])
    if not sections:
        raise _broken(source, "no text after the front matter")
    return Article(
        id=meta["id"],
        title=meta["title"],
        category=category,
        tags=_tags(meta["tags"], source),
        titles=_tags(meta["titles"], source, key="titles") if "titles" in meta else (),
        facts=parse_facts(meta["facts"], source=source) if "facts" in meta else (),
        sections=sections,
    )


def _broken(source: str, problem: str) -> KnowledgeBaseError:
    return KnowledgeBaseError(f"Knowledge base article {source}: {problem}")


def _front_matter(lines: list[str], source: str) -> dict[str, str]:
    """`key: value` lines (file line numbers in errors: the opening fence is line 1)."""
    meta: dict[str, str] = {}
    for number, line in enumerate(lines, start=2):
        if not line.strip():
            continue
        key, colon, value = line.partition(":")
        if not colon or not key.strip() or not value.strip():
            raise _broken(source, f"front matter line {number} is not 'key: value': {line!r}")
        meta[key.strip()] = value.strip()
    return meta


def _tags(raw: str, source: str, *, key: str = "tags") -> tuple[str, ...]:
    if not (raw.startswith("[") and raw.endswith("]")):
        raise _broken(source, f"{key} must be a [list, of, words], got {raw!r}")
    return tuple(tag.strip() for tag in raw[1:-1].split(",") if tag.strip())


def parse_facts(raw: str, *, source: str) -> tuple[Fact, ...]:
    """`[quantity = word, word; quantity = word]` → facts. Raises KnowledgeBaseError naming
    `source` for anything unusable."""
    if not (raw.startswith("[") and raw.endswith("]")):
        raise _broken(source, f"facts must be a [quantity = words; …] list, got {raw!r}")
    facts = []
    for entry in filter(str.strip, raw[1:-1].split(";")):
        amount, equals, words = entry.partition("=")
        stated = quantities(amount)
        terms = tuple(fold(w).strip() for w in words.split(",") if w.strip())
        if not equals or not stated or not terms:
            raise _broken(source, f"fact {entry.strip()!r} must be 'quantity = word, word'")
        facts.append(Fact(quantities=stated, terms=terms))
    return tuple(facts)


def _sections(body: list[str]) -> tuple[Section, ...]:
    """One section per `##` heading, plus the opening paragraph; the `#` title line is dropped."""
    sections: list[Section] = []
    heading, paragraph = "", []
    for line in body:
        if line.startswith("## "):
            sections.append(Section(heading=heading, text=" ".join(paragraph)))
            heading, paragraph = line[3:].strip(), []
        elif line.strip() and not line.startswith("# "):
            paragraph.append(line.strip())
    sections.append(Section(heading=heading, text=" ".join(paragraph)))
    return tuple(s for s in sections if s.text)


SKIPPED_FILES = frozenset({"README.md"})
KNOWLEDGE_DIR_SETTING = "INTAKE_KNOWLEDGE_DIR"


def load_articles(folder: Path) -> list[Article]:
    """Every article in `folder` (`*.md` except the README), sorted by id. Raises
    KnowledgeBaseError for a missing or empty folder and for any unusable article."""
    if not folder.is_dir():
        raise KnowledgeBaseError(
            f"Knowledge base folder {folder} not found. Fix: point {KNOWLEDGE_DIR_SETTING} at the "
            "folder of articles (default: knowledge_base in the repository root)."
        )
    paths = sorted(p for p in folder.glob("*.md") if p.name not in SKIPPED_FILES)
    if not paths:
        raise KnowledgeBaseError(
            f"Knowledge base folder {folder} has no articles (*.md files besides README.md)."
        )
    return sorted((_load(path) for path in paths), key=lambda article: article.id)


def _load(path: Path) -> Article:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _broken(str(path), f"cannot read it: {exc}") from exc
    article = parse_article(text, source=str(path))
    if article.id != path.stem:
        raise _broken(str(path), f"id {article.id!r} must match the file name ({path.stem!r})")
    return article
