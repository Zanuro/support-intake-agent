"""Numbers tied to a condition (TASK-055).

An article that gives different numbers for different cases ("Tents: 2 years. Boots: 1 year.")
lists them in its front matter, each case with the words a reply may name it by in English,
Spanish and Portuguese:

    facts: [2 years = tent, tents, tienda, carpa, barraca; 1 year = boots, botas]

`misplaced_facts` finds a number a policy answer gives to the wrong case ("Las botas tienen 2 años
de garantía"). The quantity check (`numbers.invented_numbers`) can't: both numbers are in the
article. Lenient by design: a number with no case named near it is not checked.
"""

import re
import unicodedata
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from intake_agent.knowledge.numbers import numeric_text, quantities, quantity_spans
from intake_agent.knowledge.port import KnowledgeBaseError

Quantity = frozenset[tuple[str, str]]


class Fact(BaseModel):
    model_config = ConfigDict(frozen=True)

    quantities: Quantity  # ("2", "years"); a range has two numbers
    terms: tuple[str, ...]  # folded case words: lowercase, no accents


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


def fold(text: str) -> str:
    """Lowercase without accents, one character for one, so positions still line up."""
    return "".join(_fold_char(c) for c in text).lower()


def _fold_char(char: str) -> str:
    plain = unicodedata.normalize("NFKD", char).encode("ascii", "ignore").decode()
    return plain[:1] or " "


# What may stand between a number and the case it is for: "2 años para las tiendas".
_FOR = re.compile(
    r"(?:\s+|\b(?:for|on|of|the|para|por|en|em|de|del|da|do|das|dos|el|la|las|los|as|os|a|o|"
    r"nas|nos|no|na)\b)*"
)
# Clauses: a number goes with a case in the same sentence part ("las botas tienen 1 año | y |
# las tiendas 2 años"). "$6.95" and "1,000" stay whole.
_CLAUSE = re.compile(
    r"(?<!\d)[.,](?!\d)|[;!?\n\u00bf\u00a1]|\s[-\u2013\u2014]\s"
    r"|\s(?:and|or|but|while|y|o|pero|mientras|e|ou|mas|enquanto)\s"
)


def misplaced_facts(reply: str, facts: Sequence[Fact]) -> list[str]:
    """Numbers in `reply` given to a case whose fact says otherwise, e.g. "botas: 2 years (the
    article gives 1 year)": the nearest case named with the number disagrees and none agrees.
    Empty when every checked number matches its case."""
    found: list[str] = []
    for clause in _CLAUSE.split(numeric_text(reply)):
        folded = fold(clause)
        named = _named_terms(folded, facts)
        for start, end, stated in quantity_spans(folded):
            cases = _cases_for(folded, start, end, named)
            units = {unit for _, unit in stated}
            verdicts = [(term, _facts_for(term, units, facts)) for term in cases]
            verdicts = [(term, own) for term, own in verdicts if own]
            if not verdicts or any(_agrees(stated, own) for _, own in verdicts):
                continue
            term, own = verdicts[0]
            given = " or ".join(dict.fromkeys(_said(f.quantities) for f in own))
            found.append(f"{term}: {_said(stated)} (the article gives {given})")
    return list(dict.fromkeys(found))


def _named_terms(folded: str, facts: Sequence[Fact]) -> list[tuple[int, int, str]]:
    terms = {t for f in facts for t in f.terms}
    spans = [
        (m.start(), m.end(), term)
        for term in terms
        for m in re.finditer(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", folded)
    ]
    # A longer term wins where two overlap ("sleeping bags" over "bags").
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    kept: list[tuple[int, int, str]] = []
    for span in spans:
        if not kept or span[0] >= kept[-1][1]:
            kept.append(span)
    return kept


def _cases_for(folded: str, start: int, end: int, named: list[tuple[int, int, str]]) -> list[str]:
    """The cases a number may be for, likeliest first: one named right after it ("2 años para las
    tiendas"), else those before it, nearest first ("las botas tienen 1 año"). A case named later
    in the clause is not taken ("within 7 days of the date shown in the tracking" is not about
    tracking)."""
    after = [s for s in named if s[0] >= end]
    if after and _FOR.fullmatch(folded[end : after[0][0]]):
        return [after[0][2]]
    return [s[2] for s in reversed(named) if s[1] <= start]


def _facts_for(term: str, units: set[str], facts: Sequence[Fact]) -> list[Fact]:
    return [f for f in facts if term in f.terms and _unit(f) & units]


def _agrees(stated: Quantity, own: list[Fact]) -> bool:
    """Lenient: any case named before the number that gives it counts ("the warehouse inspects a
    returned item within 3 business days" is about the inspection)."""
    return any(stated <= f.quantities for f in own)


def _unit(fact: Fact) -> set[str]:
    return {unit for _, unit in fact.quantities}


def _said(quantity: Quantity) -> str:
    numbers = sorted((n for n, _ in quantity), key=float)
    unit = next(iter(quantity))[1]
    if unit in ("usd", "eur"):
        sign = "$" if unit == "usd" else "€"
        return " to ".join(f"{sign}{n}" for n in numbers)
    if numbers == ["1"]:
        unit = unit.removesuffix("s")
    return f"{' to '.join(numbers)} {unit}"


def _broken(source: str, problem: str) -> KnowledgeBaseError:
    return KnowledgeBaseError(f"Knowledge base article {source}: {problem}")
