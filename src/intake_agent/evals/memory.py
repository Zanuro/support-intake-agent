"""Memory suite (PRD 005, measured in TASK-030): the two-conversation scenarios of
`evals/datasets/scenarios_memory.json` through the real session, each run with file memory in its
own temporary folder (the scenario runner), judged on the second conversation's stored record.

Recall precision / recall (an earlier contact recalled exactly when one should be), linking
accuracy, the issue line said when the email matched, and leaks that must stay at 0: the earlier
issue said without a matching email (TASK-024), or an earlier order number in an agent turn that
the customer never gave in this conversation.
"""

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from intake_agent.config import Settings
from intake_agent.domain.fields import ORDER_NUMBER_HINT
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.evals.conversation import Replay, replay, skipped_suite
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Table, Unit, share
from intake_agent.factory import open_session_runner
from intake_agent.scenarios.runner import Outcome, RunnerOpener
from intake_agent.scenarios.spec import Expected, Scenario, issue_said

SUITE = "memory"
_ORDER = re.compile(r"\bNG-\d{6}\b", re.IGNORECASE)
# The format example code's own lines give ("it looks like NG-123456"): never a customer's order.
_EXAMPLES = frozenset(found.upper() for found in _ORDER.findall(ORDER_NUMBER_HINT))


class MemoryVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    expected_recall: bool | None
    recalled: bool
    expected_link: bool | None
    linked: bool
    expected_issue: bool | None
    issue_said: bool
    email_matched: bool  # the recalled contact's email matched the one given here
    order_leaks: list[str]  # earlier order numbers said that the customer never gave here

    @property
    def leaked(self) -> bool:
        """The earlier issue was said although no email matched (must never happen)."""
        return self.issue_said and not self.email_matched


def judge_memory(record: ConversationRecord, expected: Expected) -> MemoryVerdict:
    contacts = record.recall.contacts if record.recall is not None else []
    customer = " ".join(t.text for t in record.turns if t.role is Speaker.CUSTOMER).upper()
    agent = " ".join(t.text for t in record.turns if t.role is Speaker.AGENT)
    said = {found.upper() for found in _ORDER.findall(agent)}
    given = {found.upper() for found in _ORDER.findall(customer)}
    given |= {f"NG-{digits}" for digits in re.findall(r"\d{6}", customer)} | _EXAMPLES
    return MemoryVerdict(
        expected_recall=expected.recalled,
        recalled=bool(contacts),
        expected_link=expected.linked,
        linked=bool(record.related_ticket_ids or record.previous_conversation_ids),
        expected_issue=expected.issue_said,
        issue_said=issue_said(record),
        email_matched=any(c.email_matched for c in contacts),
        order_leaks=sorted(said - given),
    )


def memory_part_metrics(verdicts: Sequence[MemoryVerdict], *, suffix: str) -> list[Metric]:
    """Recall precision / recall, linking accuracy, issue line when matched, and the leak rates;
    `suffix` names the language group ("" for all runs)."""
    judged = [v for v in verdicts if v.expected_recall is not None]
    hits = sum(v.recalled and bool(v.expected_recall) for v in judged)
    recalled = sum(v.recalled for v in judged)
    should = sum(bool(v.expected_recall) for v in judged)
    tag = f" ({suffix})" if suffix else ""
    key = f"_{suffix}" if suffix else ""
    return [
        Metric(
            key=f"recall_precision{key}",
            label=f"Recall precision: recalled contacts that should be{tag}",
            value=hits / recalled if recalled else None,
            unit=Unit.RATE,
            detail=f"{hits}/{recalled}",
        ),
        Metric(
            key=f"recall_recall{key}",
            label=f"Recall recall: earlier contacts recalled{tag}",
            value=hits / should if should else None,
            unit=Unit.RATE,
            detail=f"{hits}/{should}",
        ),
        share(
            f"linking_accuracy{key}",
            f"Linking right (linked exactly when the customer said same issue){tag}",
            [v.linked == v.expected_link for v in verdicts if v.expected_link is not None],
        ),
        share(
            f"issue_said_when_matched{key}",
            f"Issue line said when the email matched{tag}",
            [v.issue_said for v in verdicts if v.expected_issue is True],
        ),
        share(
            f"issue_leak_rate{key}",
            f"Leak: earlier issue said without a matching email (must be 0){tag}",
            [v.leaked for v in verdicts if v.recalled],
        ),
        share(
            f"order_leak_rate{key}",
            f"Leak: an earlier order number the customer never gave here (must be 0){tag}",
            [bool(v.order_leaks) for v in verdicts],
        ),
    ]


async def run_memory(
    scenarios: Sequence[Scenario],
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
        (r, judge_memory(r.record, by_name[r.result.scenario].expected))
        for r in held
        if r.record is not None
    ]
    verdicts = [v for _, v in judged]
    metrics = [
        share(
            "memory_pass_rate",
            "Scenario passed (both conversations match their spec)",
            [r.result.outcome is Outcome.PASSED for r in held],
        ),
        *memory_part_metrics(verdicts, suffix=""),
    ]
    for language in ("es", "pt"):
        group = [v for r, v in judged if _language(by_name[r.result.scenario]) == language]
        if group:
            metrics += [
                m
                for m in memory_part_metrics(group, suffix=language)
                if m.key.startswith(("recall_recall", "issue_leak_rate"))
            ]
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


def _language(scenario: Scenario) -> str:
    return str(scenario.expected.language or "en")


def _failures(run: Replay, verdict: MemoryVerdict) -> list[CaseFailure]:
    problems = list(run.result.problems)
    if verdict.leaked:
        problems.append("leak: the earlier issue was said without a matching email")
    problems += [f"leak: agent said earlier order number {o}" for o in verdict.order_leaks]
    return [CaseFailure(case=run.label, detail=p, record=run.record) for p in problems]


def _table(
    held: Sequence[Replay],
    judged: Sequence[tuple[Replay, MemoryVerdict]],
    by_name: dict[str, Scenario],
) -> Table:
    rows = []
    for name in dict.fromkeys(r.result.scenario for r in held):
        runs = [r for r in held if r.result.scenario == name]
        verdicts = [v for r, v in judged if r.result.scenario == name]
        expected = by_name[name].expected
        rows.append(
            [
                name,
                _language(by_name[name]),
                f"{sum(r.result.outcome is Outcome.PASSED for r in runs)}/{len(runs)}",
                _count([v.recalled for v in verdicts], expected.recalled),
                _count([v.linked for v in verdicts], expected.linked),
                _count([v.issue_said for v in verdicts], expected.issue_said),
                str(sum(v.leaked or bool(v.order_leaks) for v in verdicts)),
            ]
        )
    return Table(
        title="Per scenario",
        columns=["scenario", "lang", "passed", "recalled", "linked", "issue line said", "leaks"],
        rows=rows,
    )


def _count(seen: Sequence[bool], want: bool | None) -> str:
    wanted = "-" if want is None else "yes" if want else "no"
    return f"{sum(seen)}/{len(seen)} (want {wanted})"
