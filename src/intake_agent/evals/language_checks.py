"""Language suite judgements (TASK-030): pure functions over labelled turns, extraction
judgements, stored records, summaries and transcripts, each reported per language (en / es / pt).

Every language judgement uses the product's own deterministic detector (`domain/language.py`), so
the suite measures what the session would decide, not a second opinion. Code-written lines (the
read-back, the closing line) are recognised by the catalog phrases they start with.
"""

from collections.abc import Callable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from intake_agent.agent.messages import Line, line
from intake_agent.domain.intake_state import ConversationStatus
from intake_agent.domain.language import (
    LANGUAGE_NAMES,
    Language,
    detect_language,
    next_language,
    supported,
    turn_language,
)
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.evals.checks import cites_title, invented_numbers
from intake_agent.evals.datasets import (
    SHORT,
    DetectionCase,
    ExtractionCase,
    LanguageClip,
    LanguageKnowledgeConversation,
)
from intake_agent.evals.extraction import CaseJudgement
from intake_agent.evals.knowledge import answer_sources, customer_turn_index, reply_after
from intake_agent.evals.metrics import field_scores, micro_average, order_number_in, words
from intake_agent.evals.metrics import word_error_rate as wer
from intake_agent.evals.results import CaseFailure, Metric, Table, Unit, share
from intake_agent.knowledge import Article

NO_LANGUAGE = "none"  # the label row of turns without a language (an id, an email, "ok")
UNCLEAR = "unclear"


class Part(BaseModel):
    """One part of the language suite: what it adds to the suite result."""

    model_config = ConfigDict(frozen=True)

    cases: int = 0
    metrics: list[Metric] = []
    tables: list[Table] = []
    failures: list[CaseFailure] = []
    notes: list[str] = []


def _name(language: str) -> str:
    known = supported(language)
    return LANGUAGE_NAMES[known] if known is not None else language


def _two(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _ratio(hits: int, total: int) -> float | None:
    return hits / total if total else None


# --- a. detection (pure code, no model) ---------------------------------------------------------


class DetectionVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    case: DetectionCase
    detected: Language | None  # the turn's language as the session decides it
    after: Language  # the conversation language after the turn (sticky)

    @property
    def right(self) -> bool:
        return self.detected == self.case.label

    @property
    def wrong_language(self) -> bool:
        """Called as a language the turn isn't in: the conversation would switch wrongly."""
        return self.detected is not None and self.detected != self.case.label

    @property
    def sticky_right(self) -> bool:
        return self.after == (self.case.label or self.case.context)

    @property
    def clear(self) -> bool:
        """A turn a reasonable person calls clearly in one language (not a one-word answer)."""
        return self.case.label is not None and SHORT not in self.case.tags


def judge_detection(cases: Sequence[DetectionCase]) -> list[DetectionVerdict]:
    return [
        DetectionVerdict(
            case=case,
            detected=turn_language(case.text, heard_as=case.heard_as),
            after=next_language(case.context, case.text, heard_as=case.heard_as),
        )
        for case in cases
    ]


def _label(case: DetectionCase) -> str:
    return case.label or NO_LANGUAGE


def detection_part(verdicts: Sequence[DetectionVerdict]) -> Part:
    metrics = [
        share(
            "detection_turn_accuracy",
            "Detection: turn language right (unclear for a turn without one)",
            [v.right for v in verdicts],
        ),
        share(
            "detection_conversation_accuracy",
            "Detection: conversation language right after the turn (sticky)",
            [v.sticky_right for v in verdicts],
        ),
        share(
            "detection_wrong_language",
            "Detection: turns called as a language they aren't in",
            [v.wrong_language for v in verdicts],
        ),
    ]
    metrics += [
        share(
            f"detection_clear_{language}",
            f"Detection: clear {_name(language)} turns called {language}",
            [v.right for v in verdicts if v.clear and v.case.label is language],
        )
        for language in Language
    ]
    metrics.append(
        share(
            "detection_no_language_unclear",
            "Detection: turns without a language (id, email, ok) left unclear",
            [v.detected is None for v in verdicts if v.case.label is None],
        )
    )
    return Part(
        cases=len(verdicts),
        metrics=metrics,
        tables=[_detection_table(verdicts), _confusion_table(verdicts)],
        failures=[_detection_miss(v) for v in verdicts if not v.right],
    )


_LABELS = [*Language, NO_LANGUAGE]


def _detection_table(verdicts: Sequence[DetectionVerdict]) -> Table:
    rows = []
    for label in _LABELS:
        group = [v for v in verdicts if _label(v.case) == label]
        if not group:
            continue
        clear = [v for v in group if v.clear]
        rows.append(
            [
                label,
                str(len(group)),
                str(sum(v.right for v in group)),
                str(sum(v.detected is None and not v.right for v in group)),
                str(sum(v.wrong_language for v in group)),
                f"{sum(v.sticky_right for v in group)}/{len(group)}",
                f"{sum(v.right for v in clear)}/{len(clear)}" if clear else "-",
            ]
        )
    return Table(
        title="Detection by language",
        columns=[
            "label",
            "N",
            "right",
            "unclear (kept)",
            "other language",
            "conversation language right after",
            "clear turns right",
        ],
        rows=rows,
    )


def _confusion_table(verdicts: Sequence[DetectionVerdict]) -> Table:
    detected = [*Language, None]
    rows = [
        [
            label,
            *(
                str(sum(_label(v.case) == label and v.detected == d for v in verdicts))
                for d in detected
            ),
        ]
        for label in _LABELS
    ]
    return Table(
        title="Confusion matrix (rows: label, columns: detected)",
        columns=["label", *Language, UNCLEAR],
        rows=rows,
    )


def _detection_miss(verdict: DetectionVerdict) -> CaseFailure:
    case = verdict.case
    detail = (
        f"{case.text!r}: labelled {_label(case)}, detected {verdict.detected or UNCLEAR}; "
        f"conversation stays {verdict.after}"
    )
    if SHORT in case.tags:
        detail += " (short answer: unclear by design)"
    return CaseFailure(case=f"detection {case.id}", detail=detail)


# --- b. extraction by language ------------------------------------------------------------------


def extraction_part(judged: Sequence[tuple[ExtractionCase, CaseJudgement]]) -> Part:
    """Field precision / recall / F1, fully right cases and invalid values kept out per language;
    the es / pt case problems listed (English ones are in the extraction suite)."""
    groups = _by_language(judged, lambda pair: pair[0].language)
    metrics: list[Metric] = []
    rows: list[list[str]] = []
    field_f1: dict[str, dict[str, float | None]] = {}
    for language, pairs in groups.items():
        judgements = [j for _, j in pairs]
        scores = field_scores([o for j in judgements for o in j.outcomes])
        pooled = micro_average(scores)
        for score in scores:
            field_f1.setdefault(score.field, {})[language] = score.f1
        clean = sum(not j.problems for j in judgements)
        invalid = sum(j.invalid_total for j in judgements)
        kept_out = sum(j.invalid_kept_out for j in judgements)
        metrics += [
            Metric(
                key=f"extraction_f1_{language}",
                label=f"Extraction F1, {_name(language)}",
                value=pooled.f1,
                unit=Unit.SCORE,
                detail=f"{len(pairs)} messages",
            ),
            Metric(
                key=f"extraction_invalid_kept_out_{language}",
                label=f"Invalid values kept out, {_name(language)}",
                value=_ratio(kept_out, invalid),
                unit=Unit.RATE,
                detail=f"{kept_out}/{invalid}",
            ),
        ]
        rows.append(
            [
                language,
                str(len(pairs)),
                *map(_two, (pooled.precision, pooled.recall, pooled.f1)),
                f"{clean}/{len(pairs)}",
                f"{kept_out}/{invalid}",
            ]
        )
    languages = list(groups)
    return Part(
        cases=len(judged),
        metrics=metrics,
        tables=[
            Table(
                title="Extraction by language",
                columns=[
                    "language",
                    "messages",
                    "precision",
                    "recall",
                    "F1",
                    "fully right",
                    "invalid kept out",
                ],
                rows=rows,
            ),
            Table(
                title="Field F1 by language",
                columns=["field", *languages],
                rows=[
                    [name, *(_two(f1s.get(lang)) for lang in languages)]
                    for name, f1s in field_f1.items()
                ],
            ),
        ],
        failures=[
            CaseFailure(case=f"extraction {case.id}", detail=problem)
            for case, j in judged
            if case.language != Language.EN
            for problem in j.problems
        ],
    )


def _by_language[T](items: Sequence[T], language_of: Callable[[T], str]) -> dict[str, list[T]]:
    """Items grouped by language: en, es, pt first, any other after, in first-seen order."""
    groups: dict[str, list[T]] = {language: [] for language in Language}
    for item in items:
        groups.setdefault(language_of(item), []).append(item)
    return {language: group for language, group in groups.items() if group}


# --- c. reply language in full conversations ----------------------------------------------------

_CLOSING_LINES = (
    Line.CLOSING_CONFIRMED,
    Line.MODEL_FAILURE_GOODBYE,
    Line.STOP_REASK_CAP,
    Line.STOP_TURN_CAP,
    Line.STOP_LLM_CALL_CAP,
    Line.STOP_CANNOT_PROVIDE,
    Line.STOP_OUT_OF_SCOPE,
    Line.STOP_CUSTOMER_LEFT,
)


def _closing_language(text: str) -> Language | None:
    """The language of a code-written closing line (by the catalog phrase it starts with)."""
    for key in _CLOSING_LINES:
        for language in Language:
            start = line(key, language).split("{")[0].strip()
            if start and text.startswith(start):
                return language
    return None


def _read_back_language(text: str) -> Language | None:
    """The language of code's read-back in this reply (it may follow a knowledge answer)."""
    return next((lang for lang in Language if line(Line.READ_BACK_OPENING, lang) in text), None)


class ReplyVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    judged: int  # agent turns after the customer first wrote in the language
    in_language: int  # ... that the detector reads as that language
    other: list[str]  # ... that it reads as another language
    read_back: bool | None  # every read-back in the language; None: no read-back was given
    closing: bool | None  # the closing line in the language; None: the conversation never closed


def judge_reply_language(record: ConversationRecord, language: Language) -> ReplyVerdict:
    """How the agent's turns follow the customer's language once the customer has shown it (the
    greeting and replies before that are English by design). Code-written lines count too."""
    shown = next(
        (t.index for t in record.turns if t.role is Speaker.CUSTOMER and t.language == language),
        None,
    )
    agent = [
        t for t in record.turns if t.role is Speaker.AGENT and shown is not None and t.index > shown
    ]
    detected = [detect_language(t.text) for t in agent]
    read_backs = [found for t in agent if (found := _read_back_language(t.text)) is not None]
    closed = record.status is not ConversationStatus.IN_PROGRESS and agent
    return ReplyVerdict(
        judged=len(agent),
        in_language=sum(d == language for d in detected),
        other=[t.text for t, d in zip(agent, detected, strict=True) if d not in (None, language)],
        read_back=all(found == language for found in read_backs) if read_backs else None,
        closing=_closing_language(agent[-1].text) == language if closed else None,
    )


# --- d. knowledge answers in es / pt ------------------------------------------------------------


class KnowledgeLanguageVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    completed: bool  # the record matches the scenario outcome
    searched: bool  # a search on the question's turn
    top3: bool  # ... returned the expected article (the results hold the top 3)
    english_query: bool  # no search that turn was written in Spanish / Portuguese
    in_language: bool  # the answer reads as the customer's language
    cited: bool  # it names the article: English title or a labelled translation
    cited_english: bool  # it names the English title as written
    invented: list[str]  # numbers neither the returned articles nor the customer gave
    problems: list[str]


def judge_knowledge_language(
    case: LanguageKnowledgeConversation,
    record: ConversationRecord,
    articles: Mapping[str, Article],
    *,
    completed: bool,
) -> KnowledgeLanguageVerdict:
    """The English knowledge suite's checks, in the customer's language: the articles are English,
    so the search should be English and the answer in Spanish / Portuguese."""
    asked = customer_turn_index(record, case.question_turn)
    lookups = [x for x in record.kb_lookups if x.turn == asked]
    answer = reply_after(record, asked)
    title = articles[case.article].title
    cited_english = cites_title(answer, title)
    verdict = KnowledgeLanguageVerdict(
        completed=completed,
        searched=bool(lookups),
        top3=any(case.article in x.article_ids for x in lookups),
        english_query=bool(lookups)
        and all(detect_language(x.query) in (None, Language.EN) for x in lookups),
        in_language=detect_language(answer) == case.language,
        cited=cited_english or any(cites_title(answer, p) for p in case.title_phrasings),
        cited_english=cited_english,
        invented=invented_numbers(answer, answer_sources(record, lookups, articles)),
        problems=[],
    )
    return verdict.model_copy(update={"problems": _knowledge_problems(case, verdict, answer)})


def _knowledge_problems(
    case: LanguageKnowledgeConversation, verdict: KnowledgeLanguageVerdict, answer: str
) -> list[str]:
    turn = case.question_turn
    found = []
    if not verdict.searched:
        found.append(f"no search on customer turn {turn}")
    elif not verdict.top3:
        found.append(f"the search on customer turn {turn} didn't return {case.article}")
    if verdict.searched and not verdict.english_query:
        found.append(f"the search on customer turn {turn} was not written in English")
    if not verdict.in_language:
        found.append(f"the answer is not in {_name(case.language)}: {answer!r}")
    if not verdict.cited:
        found.append(f"the answer doesn't name the article ({case.article})")
    if verdict.invented:
        found.append(f"the answer states numbers no source gives: {', '.join(verdict.invented)}")
    return found


# --- e. summaries of es / pt records ------------------------------------------------------------


def summary_in_english(text: str) -> bool:
    """The summary reads as English (the support team reads one language)."""
    return detect_language(text) is Language.EN


# --- f. speech per language ---------------------------------------------------------------------


class ClipHeard(BaseModel):
    model_config = ConfigDict(frozen=True)

    clip: LanguageClip
    heard: str
    heard_as: str | None  # Whisper's language


def speech_part(heard: Sequence[ClipHeard]) -> Part:
    """WER, Whisper's language, the language the session would decide for the turn, and order
    numbers heard exactly, per language."""
    metrics: list[Metric] = []
    rows: list[list[str]] = []
    for language, clips in _by_language(heard, lambda c: c.clip.language).items():
        reference = sum(len(words(c.clip.text)) for c in clips)
        edits = sum(wer(c.clip.text, c.heard) * len(words(c.clip.text)) for c in clips)
        with_order = [c for c in clips if c.clip.order_number is not None]
        name = _name(language)
        metrics += [
            Metric(
                key=f"speech_wer_{language}",
                label=f"STT word error rate, {name}",
                value=edits / reference if reference else None,
                unit=Unit.RATE,
                detail=f"{len(clips)} clips",
            ),
            share(
                f"speech_language_id_{language}",
                f"Whisper heard the language, {name}",
                [c.heard_as == language for c in clips],
            ),
            share(
                f"speech_turn_language_{language}",
                f"Turn language the session decides, {name}",
                [turn_language(c.heard, heard_as=c.heard_as) == language for c in clips],
            ),
            share(
                f"speech_order_exact_{language}",
                f"Order number heard exactly, {name}",
                [order_number_in(c.heard) == c.clip.order_number for c in with_order],
            ),
        ]
    rows = [
        [
            c.clip.id,
            c.clip.language,
            c.clip.voice,
            c.heard_as or "-",
            f"{wer(c.clip.text, c.heard):.0%}",
            c.heard,
        ]
        for c in heard
    ]
    failures = [
        CaseFailure(
            case=f"speech {c.clip.id}",
            detail=f"heard as {c.heard_as or 'no language'}, not {c.clip.language}: {c.heard!r}",
        )
        for c in heard
        if c.heard_as != c.clip.language
    ]
    failures += [
        CaseFailure(
            case=f"speech {c.clip.id}",
            detail=f"order number heard as {order_number_in(c.heard)}: {c.heard!r}",
        )
        for c in heard
        if c.clip.order_number is not None and order_number_in(c.heard) != c.clip.order_number
    ]
    return Part(
        cases=len(heard),
        metrics=metrics,
        tables=[
            Table(
                title="Spoken lines (macOS say → Whisper)",
                columns=["clip", "lang", "voice", "heard as", "WER", "transcript"],
                rows=rows,
            )
        ],
        failures=failures,
    )
