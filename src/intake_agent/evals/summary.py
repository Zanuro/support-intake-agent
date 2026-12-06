"""Summary suite: labelled records are summarised again by the configured summary model (the
production `Summariser`, with its validation and fallback) and checked deterministically: the
required facts (order number, kind of problem, urgency, ticket id when complete) and the labelled
key points must be stated, and no order number or ticket id may be invented."""

import asyncio
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from intake_agent.agent import Summariser
from intake_agent.agent.summariser import SummaryProblemKind
from intake_agent.config import Settings
from intake_agent.domain.record import ConversationRecord, SummarySource
from intake_agent.evals.datasets import DatasetError, SummaryCase, SummaryDataset
from intake_agent.evals.extraction import ModelsOpener
from intake_agent.evals.metrics import Coverage, key_point_coverage
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Unit, crashed, share
from intake_agent.factory import StartupError, open_models


def required_facts(record: ConversationRecord) -> list[list[str]]:
    """The facts every summary of this record must state, each with its accepted phrasings."""
    draft = record.draft
    facts = [draft.order_number, _plain(draft.category), _plain(draft.urgency)]
    facts.append(record.ticket.ticket_id if record.ticket else None)
    return [[fact] for fact in facts if fact is not None]


def _plain(value: str | None) -> str | None:
    return None if value is None else str(value).replace("_", " ")


SUITE = "summary"


class SummaryJudgement(BaseModel):
    model_config = ConfigDict(frozen=True)

    case: str
    coverage: Coverage | None  # None: the case crashed
    generated_by: SummarySource | None = None
    model_problem: SummaryProblemKind | None = None  # why the model summary was not used
    problems: list[str] = []
    text: str = ""  # everything the summary says (summary, key points, goal, next action)
    language: str | None = None  # the conversation language of the record


async def run_summary(
    dataset: SummaryDataset,
    settings: Settings,
    *,
    root: Path,
    open_models: ModelsOpener = open_models,
) -> SuiteResult:
    try:
        async with open_models(settings) as models:
            summariser = Summariser(models.summary, timeout_s=settings.summary_timeout_s)
            judged = [await judge_summary(summariser, case, root) for case in dataset.cases]
    except StartupError as exc:
        return SuiteResult.unavailable(SUITE, exc.cause)
    summarised = [j for j in judged if j.coverage is not None]
    covered = [j.coverage for j in summarised if j.coverage is not None]
    found = sum(len(c.found) for c in covered)
    total = found + sum(len(c.missed) for c in covered)
    return SuiteResult(
        suite=SUITE,
        cases=len(judged),
        metrics=[
            Metric(
                key="coverage",
                label="Summary coverage (required facts + labelled points)",
                value=found / total if total else None,
                unit=Unit.RATE,
                detail=f"{found}/{total}",
            ),
            share(
                "invented_id_rate",
                "Model summaries that named an id the conversation never did (caught by code)",
                [j.model_problem is SummaryProblemKind.UNGROUNDED for j in summarised],
            ),
            share(
                "fallback_rate",
                "Fallback summaries (model summary unusable)",
                [j.generated_by is SummarySource.FALLBACK for j in summarised],
            ),
        ],
        failures=[CaseFailure(case=j.case, detail=p) for j in judged for p in j.problems],
    )


async def judge_summary(summariser: Summariser, case: SummaryCase, root: Path) -> SummaryJudgement:
    try:
        record = await _read_record(root / case.record)
        outcome = await summariser.summarise(record)
    except Exception as exc:  # report it and go on with the next case
        return SummaryJudgement(case=case.id, coverage=None, problems=[crashed(exc)])
    summary = outcome.summary
    text = " ".join(
        [summary.summary, *summary.key_points, summary.customer_goal, summary.next_action]
    )
    coverage = key_point_coverage([*required_facts(record), *case.key_points], text)
    problems = [f"missed: {', '.join(coverage.missed)}"] if coverage.missed else []
    if outcome.problem is not None:
        problems.append(f"fallback summary used: {outcome.problem.kind}: {outcome.problem.message}")
    return SummaryJudgement(
        case=case.id,
        coverage=coverage,
        generated_by=summary.generated_by,
        model_problem=outcome.problem.kind if outcome.problem else None,
        problems=problems,
        text=text,
        language=record.language,
    )


async def _read_record(path: Path) -> ConversationRecord:
    try:
        text = await asyncio.to_thread(path.read_text, encoding="utf-8")
        return ConversationRecord.model_validate_json(text)
    except (OSError, ValueError) as exc:
        raise DatasetError(f"Cannot read the record {path}: {exc}") from exc
