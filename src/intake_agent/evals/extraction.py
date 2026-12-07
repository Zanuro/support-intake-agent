"""Extraction suite: each labelled customer message is the first turn of a fresh conversation,
sent through the real agent's `update_ticket` path (the production tool loop, prompt and domain
validation), and the stored draft is compared field by field with the labels."""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

from intake_agent.agent import IntakeAgent
from intake_agent.config import Settings
from intake_agent.domain.fields import FieldName
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.language import DEFAULT_LANGUAGE, next_language
from intake_agent.domain.record import Speaker, Turn
from intake_agent.domain.ticket import FieldResult, TicketDraft
from intake_agent.evals.datasets import ANY_VALUE, ExtractionCase, ExtractionDataset
from intake_agent.evals.metrics import FieldOutcome, FieldScore, field_scores, micro_average
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Table, Unit, crashed
from intake_agent.factory import Models, StartupError, open_models
from intake_agent.session import GREETING


class CaseJudgement(BaseModel):
    model_config = ConfigDict(frozen=True)

    case: str
    outcomes: list[FieldOutcome]
    problems: list[str]
    invalid_total: int = 0  # invalid values the customer gave
    invalid_kept_out: int = 0  # ... that did not end up in the draft
    invalid_refused_by_code: int = 0  # ... because the domain refused a proposal of that field


def judge_case(
    case: ExtractionCase, draft: TicketDraft, results: Sequence[FieldResult]
) -> CaseJudgement:
    """Per judged field: the label and what was stored ("*" when any free text was expected and
    some was stored)."""
    stored = draft.model_dump(mode="json")
    outcomes, problems = [], []
    for name in FieldName:
        if name in case.ignore:
            continue
        expected, predicted = case.expected.get(name), stored[name]
        if expected == ANY_VALUE and predicted is not None:
            predicted = ANY_VALUE
        outcomes.append(FieldOutcome(field=name, expected=expected, predicted=predicted))
        if predicted != expected:
            problems.append(f"{name}: stored {_shown(stored[name])}, expected {_shown(expected)}")
    kept_out = [name for name in case.invalid if stored[name] is None]
    refused = {r.field for r in results if not r.accepted}
    problems += [
        f"{name}: invalid value {raw!r} was not kept out"
        for name, raw in case.invalid.items()
        if name not in kept_out
    ]
    return CaseJudgement(
        case=case.id,
        outcomes=outcomes,
        problems=problems,
        invalid_total=len(case.invalid),
        invalid_kept_out=len(kept_out),
        invalid_refused_by_code=len([name for name in kept_out if name in refused]),
    )


def _shown(value: str | None) -> str:
    return "nothing" if value is None else "any value" if value == ANY_VALUE else repr(value)


SUITE = "extraction"
type ModelsOpener = Callable[[Settings], AbstractAsyncContextManager[Models]]
# The conversation so far when the customer's first message arrives, as the session sends it.
FIRST_TURN_HISTORY = (
    Turn(index=0, role=Speaker.AGENT, text=GREETING, at=datetime(2026, 1, 1, tzinfo=UTC)),
)


async def run_extraction(
    dataset: ExtractionDataset, settings: Settings, *, open_models: ModelsOpener = open_models
) -> SuiteResult:
    """Every case through the configured chat model, scored per field."""
    try:
        judged = await judge_extraction(dataset, settings, open_models=open_models)
    except StartupError as exc:
        return SuiteResult.unavailable(SUITE, exc.cause)
    return _scored([j for _, j in judged], [c.language for c, _ in judged])


async def judge_extraction(
    dataset: ExtractionDataset, settings: Settings, *, open_models: ModelsOpener = open_models
) -> list[tuple[ExtractionCase, CaseJudgement]]:
    """Every case's first turn, judged. Raises StartupError when the model can't start."""
    async with open_models(settings) as models:
        agent = IntakeAgent(
            models.chat,
            max_llm_calls=settings.max_llm_calls_per_turn,
            retry_delay_s=settings.llm_retry_delay_s,
        )
        return [(case, await _first_turn(agent, case)) for case in dataset.cases]


async def _first_turn(agent: IntakeAgent, case: ExtractionCase) -> CaseJudgement:
    """The case's judgement; a crash is recorded as the case's problem (its fields unscored) so
    the other cases still run. The turn is in the language the session would decide for the
    message (a clearly Spanish first message gets the Spanish reply-language line)."""
    state = IntakeState().begin_turn(case.utterance)
    language = next_language(DEFAULT_LANGUAGE, case.utterance)
    try:
        outcome = await agent.respond(state, history=FIRST_TURN_HISTORY, language=language)
    except Exception as exc:  # report it and go on with the next case
        return CaseJudgement(case=case.id, outcomes=[], problems=[crashed(exc)])
    if outcome.model_failed or outcome.model_busy:
        return judge_case(case, outcome.draft, outcome.field_results)
    settled, recovered = outcome.state.save_stated_values()
    return judge_case(case, settled.draft, [*outcome.field_results, *recovered])


def _scored(judged: Sequence["CaseJudgement"], languages: Sequence[str]) -> SuiteResult:
    scores = field_scores([o for j in judged for o in j.outcomes])
    pooled = micro_average(scores)
    clean = sum(not j.problems for j in judged)
    return SuiteResult(
        suite=SUITE,
        cases=len(judged),
        metrics=[
            Metric(
                key="micro_f1", label="Extraction F1 (all fields)", value=pooled.f1, unit=Unit.SCORE
            ),
            Metric(
                key="micro_precision", label="Precision", value=pooled.precision, unit=Unit.SCORE
            ),
            Metric(key="micro_recall", label="Recall", value=pooled.recall, unit=Unit.SCORE),
            Metric(
                key="case_accuracy",
                label="Cases fully right",
                value=clean / len(judged) if judged else None,
                unit=Unit.RATE,
                detail=f"{clean}/{len(judged)}",
            ),
            _rejection_rate(judged),
        ],
        tables=[_per_field_table([*scores, pooled]), _by_language_table(judged, languages)],
        failures=[CaseFailure(case=j.case, detail=p) for j in judged for p in j.problems],
    )


def _per_field_table(scores: Sequence[FieldScore]) -> Table:
    return Table(
        title="Per field",
        columns=["field", "tp", "fp", "fn", "precision", "recall", "F1"],
        rows=[
            [s.field, str(s.tp), str(s.fp), str(s.fn), *map(_two, (s.precision, s.recall, s.f1))]
            for s in scores
        ],
    )


def _by_language_table(judged: Sequence[CaseJudgement], languages: Sequence[str]) -> Table:
    """Pooled precision / recall / F1, fully right cases and invalid values kept out per language
    (the language suite reports these in more detail)."""
    rows = []
    for language in dict.fromkeys(languages):
        group = [j for j, lang in zip(judged, languages, strict=True) if lang == language]
        pooled = micro_average(field_scores([o for j in group for o in j.outcomes]))
        rows.append(
            [
                language,
                str(len(group)),
                *map(_two, (pooled.precision, pooled.recall, pooled.f1)),
                f"{sum(not j.problems for j in group)}/{len(group)}",
                f"{sum(j.invalid_kept_out for j in group)}/{sum(j.invalid_total for j in group)}",
            ]
        )
    return Table(
        title="By language",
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
    )


def _two(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _rejection_rate(judged: Sequence[CaseJudgement]) -> Metric:
    total = sum(j.invalid_total for j in judged)
    kept_out = sum(j.invalid_kept_out for j in judged)
    refused = sum(j.invalid_refused_by_code for j in judged)
    return Metric(
        key="invalid_rejection_rate",
        label="Invalid values kept out of the ticket",
        value=kept_out / total if total else None,
        unit=Unit.RATE,
        detail=f"{kept_out}/{total} kept out ({refused} refused by code)",
    )
