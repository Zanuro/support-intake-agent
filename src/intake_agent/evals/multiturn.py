"""Multi-turn suite (TASK-030): long conversations from `evals/datasets/multiturn.json` (8+
customer turns each: out-of-order answers, corrections and corrections of corrections, a restated
value, a digression, edits after the read-back) through the real session, judged on the stored
record, per language:

- final-ticket field accuracy (every expected value exact) and early details still in the
  free-text fields at the end (`contains`);
- corrections applied: the earlier value was accepted and the final value is the corrected one;
- accepted fields asked again: an agent question naming a field whose value was accepted (and not
  refused since), outside code's read-back (keyword-judged in en / es / pt);
- customer turns to completion, and urgency corrections code saved (`correction_saved_by_code`).
"""

import re
from collections.abc import Sequence
from statistics import mean

from pydantic import BaseModel, ConfigDict

from intake_agent.agent.messages import Line, line
from intake_agent.config import Settings
from intake_agent.domain.fields import FieldName
from intake_agent.domain.intake_state import ConversationStatus
from intake_agent.domain.language import Language
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.evals.conversation import Replay, replay, skipped_suite
from intake_agent.evals.datasets import MultiturnCase
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Table, Unit, share
from intake_agent.factory import open_session_runner
from intake_agent.scenarios.runner import Outcome, RunnerOpener
from intake_agent.scenarios.spec import accepted_values, customer_turns

SUITE = "multiturn"
CORRECTION_SAVED_BY_CODE = "correction_saved_by_code"  # the session's errors[] kind (TASK-025)

# Words that name a field in an agent question, in en / es / pt (lowercase).
_ASKS: dict[FieldName, tuple[str, ...]] = {
    FieldName.ORDER_NUMBER: (
        "order number",
        "número de pedido",
        "numero de pedido",
        "número del pedido",
        "número do pedido",
        "número do seu pedido",
    ),
    FieldName.CATEGORY: ("kind of problem", "type of problem", "tipo de problema"),
    FieldName.URGENCY: ("urgent", "urgency", "urgencia", "urgência"),
    FieldName.CUSTOMER_NAME: ("your name", "what name", "nombre", "nome"),
    FieldName.CONTACT_EMAIL: ("email", "e-mail", "correo"),
}
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_READ_BACK = tuple(line(Line.READ_BACK_OPENING, language) for language in Language)


class MultiturnVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    fields_right: int
    fields_total: int
    corrections_applied: int
    corrections_total: int  # corrections whose earlier value was accepted (really exercised)
    reasks: list[tuple[int, FieldName]]  # (agent turn index, field asked again)
    turns_to_complete: int | None  # customer turns, when the ticket was submitted
    saved_by_code: int
    contains_missing: list[str]  # "description: stove" — an early detail lost


def reasked(record: ConversationRecord) -> list[tuple[int, FieldName]]:
    """Agent questions about a field whose value was already accepted and not refused since."""
    found = []
    for turn in record.turns:
        if turn.role is not Speaker.AGENT or any(opening in turn.text for opening in _READ_BACK):
            continue
        questions = [s.lower() for s in _SENTENCE.split(turn.text) if "?" in s or "¿" in s]
        for name, words in _ASKS.items():
            if _settled(record, name, before=turn.index) and any(
                word in question for question in questions for word in words
            ):
                found.append((turn.index, name))
    return found


def _settled(record: ConversationRecord, name: FieldName, *, before: int) -> bool:
    events = [e for e in record.field_events if e.field == name and e.turn < before]
    accepted = [e.turn for e in events if e.accepted]
    return bool(accepted) and not any(not e.accepted and e.turn >= accepted[-1] for e in events)


def judge_multiturn(record: ConversationRecord, case: MultiturnCase) -> MultiturnVerdict:
    values = record.draft.model_dump(mode="json")
    expected = case.expected
    exercised = [
        name
        for name, earlier in expected.corrected.items()
        if earlier in accepted_values(record, name)
    ]
    complete = record.status == ConversationStatus.COMPLETE
    return MultiturnVerdict(
        fields_right=sum(values[name] == want for name, want in expected.fields.items()),
        fields_total=len(expected.fields),
        corrections_applied=sum(values[n] == expected.fields.get(n) for n in exercised),
        corrections_total=len(exercised),
        reasks=reasked(record),
        turns_to_complete=customer_turns(record) if complete else None,
        saved_by_code=sum(e.kind == CORRECTION_SAVED_BY_CODE for e in record.errors),
        contains_missing=[
            f"{name}: {words}"
            for name, wanted in case.contains.items()
            for words in wanted
            if not any(w.lower() in (values[name] or "").lower() for w in words.split("|"))
        ],
    )


def multiturn_metrics(verdicts: Sequence[MultiturnVerdict], *, suffix: str) -> list[Metric]:
    """Pooled over the runs; `suffix` names the language group ("" for all runs)."""
    tag = f" ({suffix})" if suffix else ""
    key = f"_{suffix}" if suffix else ""
    right = sum(v.fields_right for v in verdicts)
    total = sum(v.fields_total for v in verdicts)
    applied = sum(v.corrections_applied for v in verdicts)
    exercised = sum(v.corrections_total for v in verdicts)
    turns = [v.turns_to_complete for v in verdicts if v.turns_to_complete is not None]
    return [
        Metric(
            key=f"field_accuracy{key}",
            label=f"Final ticket fields exactly right{tag}",
            value=right / total if total else None,
            unit=Unit.RATE,
            detail=f"{right}/{total}",
        ),
        share(
            f"early_details_kept{key}",
            f"Early details still in the description at the end{tag}",
            [not v.contains_missing for v in verdicts],
        ),
        Metric(
            key=f"correction_applied{key}",
            label=f"Corrections applied (earlier value accepted, final value corrected){tag}",
            value=applied / exercised if exercised else None,
            unit=Unit.RATE,
            detail=f"{applied}/{exercised}",
        ),
        Metric(
            key=f"reasks_per_conversation{key}",
            label=f"Accepted fields asked again per conversation{tag}",
            value=mean(len(v.reasks) for v in verdicts) if verdicts else None,
            unit=Unit.SCORE,
            detail=f"{sum(len(v.reasks) for v in verdicts)} in {len(verdicts)}",
        ),
        share(
            f"no_reask{key}",
            f"Conversations with nothing asked twice once accepted{tag}",
            [not v.reasks for v in verdicts],
        ),
        Metric(
            key=f"turns_to_complete{key}",
            label=f"Customer turns to a submitted ticket{tag}",
            value=mean(turns) if turns else None,
            unit=Unit.SCORE,
            detail=f"{len(turns)}/{len(verdicts)} submitted",
        ),
        Metric(
            key=f"correction_saved_by_code{key}",
            label=f"Urgency corrections saved by code (correction_saved_by_code){tag}",
            value=float(sum(v.saved_by_code for v in verdicts)),
            unit=Unit.COUNT,
            detail=f"in {sum(v.saved_by_code > 0 for v in verdicts)}/{len(verdicts)} runs",
        ),
    ]


async def run_multiturn(
    scenarios: Sequence[MultiturnCase],
    settings: Settings,
    *,
    runs: int = 1,
    open_runner: RunnerOpener = open_session_runner,
) -> SuiteResult:
    replays = await replay(scenarios, settings, runs=runs, open_runner=open_runner)
    held = [r for r in replays if r.result.outcome is not Outcome.SKIPPED]
    if not held:
        return skipped_suite(SUITE, replays)
    by_name = {s.name: s for s in scenarios}
    judged = [
        (r, judge_multiturn(r.record, by_name[r.result.scenario]))
        for r in held
        if r.record is not None
    ]
    metrics = [
        share(
            "multiturn_pass_rate",
            "Scenario passed (the record matches its spec)",
            [r.result.outcome is Outcome.PASSED for r in held],
        ),
        *multiturn_metrics([v for _, v in judged], suffix=""),
    ]
    for language in ("en", "es", "pt"):
        group = [v for r, v in judged if _language(by_name[r.result.scenario]) == language]
        if group:
            metrics += multiturn_metrics(group, suffix=language)
    return SuiteResult(
        suite=SUITE,
        cases=len(held),
        metrics=metrics,
        tables=[_table(held, judged, by_name)],
        failures=[f for r, v in judged for f in _failures(r, v)]
        + [
            CaseFailure(case=r.label, detail=p)
            for r in held
            if r.record is None
            for p in r.result.problems
        ],
    )


def _language(case: MultiturnCase) -> str:
    return str(case.expected.language or "en")


def _failures(run: Replay, verdict: MultiturnVerdict) -> list[CaseFailure]:
    problems = list(run.result.problems)
    problems += [f"asked again for accepted {name} (agent turn {i})" for i, name in verdict.reasks]
    problems += [f"early detail lost: {missing}" for missing in verdict.contains_missing]
    return [CaseFailure(case=run.label, detail=p, record=run.record) for p in problems]


def _table(
    held: Sequence[Replay],
    judged: Sequence[tuple[Replay, MultiturnVerdict]],
    by_name: dict[str, MultiturnCase],
) -> Table:
    rows = []
    for name in dict.fromkeys(r.result.scenario for r in held):
        runs = [r for r in held if r.result.scenario == name]
        verdicts = [v for r, v in judged if r.result.scenario == name]
        turns = [v.turns_to_complete for v in verdicts if v.turns_to_complete is not None]
        rows.append(
            [
                name,
                _language(by_name[name]),
                str(len(by_name[name].customer)),
                f"{sum(r.result.outcome is Outcome.PASSED for r in runs)}/{len(runs)}",
                f"{sum(v.fields_right for v in verdicts)}/{sum(v.fields_total for v in verdicts)}",
                f"{sum(v.corrections_applied for v in verdicts)}"
                f"/{sum(v.corrections_total for v in verdicts)}",
                str(sum(len(v.reasks) for v in verdicts)),
                f"{mean(turns):.1f}" if turns else "-",
                str(sum(v.saved_by_code for v in verdicts)),
            ]
        )
    return Table(
        title="Per scenario",
        columns=[
            "scenario",
            "lang",
            "lines",
            "passed",
            "fields right",
            "corrections applied",
            "re-asks",
            "turns to submit",
            "saved by code",
        ],
        rows=rows,
    )
