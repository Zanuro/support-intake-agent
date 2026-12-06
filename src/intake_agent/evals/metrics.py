"""Eval metrics: pure functions over measured outcomes (no I/O, no models)."""

import re
import unicodedata
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import spoken_email


class FieldOutcome(BaseModel):
    """One field of one case: the labelled value and the value the system stored."""

    model_config = ConfigDict(frozen=True)

    field: str
    expected: str | None
    predicted: str | None


class FieldScore(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: str
    tp: int
    fp: int
    fn: int

    @property
    def precision(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fp)

    @property
    def recall(self) -> float | None:
        return _ratio(self.tp, self.tp + self.fn)

    @property
    def f1(self) -> float | None:
        return _ratio(2 * self.tp, 2 * self.tp + self.fp + self.fn)


def field_scores(outcomes: Sequence[FieldOutcome]) -> list[FieldScore]:
    """Precision / recall / F1 per field, in first-seen order. A stored value that differs from
    the label is both a false positive (wrong value stored) and a false negative (right one
    missed)."""
    counts: dict[str, tuple[int, int, int]] = {}
    for outcome in outcomes:
        tp, fp, fn = counts.get(outcome.field, (0, 0, 0))
        hit = outcome.predicted is not None and outcome.predicted == outcome.expected
        tp += hit
        fp += outcome.predicted is not None and not hit
        fn += outcome.expected is not None and not hit
        counts[outcome.field] = (tp, fp, fn)
    return [FieldScore(field=f, tp=tp, fp=fp, fn=fn) for f, (tp, fp, fn) in counts.items()]


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


ALL_FIELDS = "all fields"


def micro_average(scores: Sequence[FieldScore]) -> FieldScore:
    """Every field's counts pooled: the headline extraction score."""
    return FieldScore(
        field=ALL_FIELDS,
        tp=sum(s.tp for s in scores),
        fp=sum(s.fp for s in scores),
        fn=sum(s.fn for s in scores),
    )


# Ids are one word however they are written or heard: "N G 4 8 2 9 1 3", "NG-482913",
# "NG 482913", "NG482,913" and "TKT, 7K4Q2M" all become one token.
_SPELLED_RUN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9](?:[ ,.-]+[A-Za-z0-9](?![A-Za-z0-9]))+")
_PREFIX_GAP = re.compile(r"\b([A-Z]{2,4})[ ,-]+(?=[A-Z0-9]*\d)|\b([A-Za-z]{2,4})-(?=\w*\d)")
_THOUSANDS = re.compile(r"(?<=\d)[,.](?=\d{3}\b)")
_INNER_HYPHEN = re.compile(r"(?<=[A-Za-z0-9])-(?=[A-Za-z0-9])")


def _join_ids(text: str) -> str:
    text = _SPELLED_RUN.sub(lambda m: re.sub(r"[ ,.-]", "", m.group()), text)
    text = _PREFIX_GAP.sub(lambda m: m.group(1) or m.group(2), text)
    return _INNER_HYPHEN.sub("", _THOUSANDS.sub("", text))


def words(text: str) -> list[str]:
    """Lowercase words without accents or punctuation, ids joined: what WER compares."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", _join_ids(plain).lower()).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    """(substitutions + deletions + insertions) / reference words (Levenshtein over words)."""
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, start=1):
        current = [i]
        for j, hyp_word in enumerate(hyp, start=1):
            substitution = previous[j - 1] + (ref_word != hyp_word)
            current.append(min(substitution, previous[j] + 1, current[j - 1] + 1))
        previous = current
    return previous[-1] / len(ref)


# English digit words as speech recognition may write them ("o"/"oh" left out: "o" is a
# Portuguese and Spanish word).
_DIGIT_WORDS = dict(
    zip(
        ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"],
        "0123456789",
        strict=True,
    )
)
_DIGIT_GAP = re.compile(r"(?<=\d) (?=\d)")
_ORDER_PREFIX_GAP = re.compile(r"\bng (?=\d)")
_ORDER_NUMBER = re.compile(r"\bng(\d{6})\b")
_SIX_DIGITS = re.compile(r"\b(\d{6})\b")


def order_number_in(text: str) -> str | None:
    """The first order number (NG- + 6 digits) in a transcript, in canonical form."""
    tokens = " ".join(_DIGIT_WORDS.get(token, token) for token in words(text))
    joined = _ORDER_PREFIX_GAP.sub("ng", _DIGIT_GAP.sub("", tokens))
    found = _ORDER_NUMBER.search(joined) or _SIX_DIGITS.search(joined)
    return f"NG-{found.group(1)}" if found else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """The q-th percentile (0 to 100), linear between the closest ranks; None without values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = q / 100 * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


class Coverage(BaseModel):
    """Which labelled key points a text states (each point named by its first phrasing)."""

    model_config = ConfigDict(frozen=True)

    found: list[str]
    missed: list[str]

    @property
    def rate(self) -> float | None:
        return _ratio(len(self.found), len(self.found) + len(self.missed))


def key_point_coverage(points: Sequence[Sequence[str]], text: str) -> Coverage:
    """A point is covered when the text says any of its phrasings (case, punctuation and id
    spelling ignored)."""
    said = f" {' '.join(words(text))} "
    found, missed = [], []
    for phrasings in points:
        hit = any(f" {' '.join(words(phrase))} " in said for phrase in phrasings)
        (found if hit else missed).append(phrasings[0])
    return Coverage(found=found, missed=missed)


_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")


def email_in(text: str) -> str | None:
    """The first email address in a transcript, written, spoken ("ana dot silva at example dot
    com") or spelled ("D-A-N-A at …"), read the way the domain's email normaliser reads it."""
    found = _EMAIL.search(spoken_email(text))
    return found.group().rstrip(".") if found else None


def heard_back(kind: str, value: str, transcript: str) -> bool:
    """The transcript holds exactly this critical value (`kind`: order_number, ticket_id,
    email)."""
    if kind == "order_number":
        return order_number_in(transcript) == value
    if kind == "email":
        return email_in(transcript) == value.lower()
    return words(value)[0] in words(transcript)


def order_digits_heard(order_number: str, transcript: str) -> bool:
    """The order number's six digits come through as one run, even with a misheard prefix
    ("MG559204"): what the domain's grounding check needs to accept the number."""
    tokens = " ".join(_DIGIT_WORDS.get(token, token) for token in words(transcript))
    runs = re.findall(r"\d+", _DIGIT_GAP.sub("", tokens))
    return order_number.removeprefix("NG-") in runs
