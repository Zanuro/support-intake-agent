"""Conversation suite: the scenario specs (TASK-009 `evals/datasets/scenarios.json` plus the
messy variants) replayed through the scenario runner, which builds the real session through the
factory; rates come from the records the session stored."""

import asyncio
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from intake_agent.agent.problems import ProblemKind
from intake_agent.config import Settings
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.record import ChannelKind, ConversationRecord, Speaker, Turn
from intake_agent.evals.checks import offers_lookup
from intake_agent.evals.results import CaseFailure, Metric, SuiteResult, Table, Unit, share
from intake_agent.factory import open_session_runner
from intake_agent.scenarios.runner import Outcome, RunnerOpener, ScenarioResult, run_scenario
from intake_agent.scenarios.spec import Scenario

SUITE = "conversation"
# Model replies code replaced because they broke a rule (agent/intake_agent.py `finish`).
REPLY_GUARDS = frozenset(
    {
        ProblemKind.LEAKED_STATE_BRIEF,
        ProblemKind.LEAKED_SYSTEM_PROMPT,
        ProblemKind.PREMATURE_SUBMIT_CLAIM,
        ProblemKind.IMITATED_READ_BACK,
    }
)


@dataclass(frozen=True)
class Replay:
    """One run of one scenario: the runner's verdict and the record it stored (None if it
    crashed or was skipped)."""

    run: int
    result: ScenarioResult
    record: ConversationRecord | None

    @property
    def label(self) -> str:
        return f"{self.result.scenario} ({self.result.channel}) run {self.run}"


async def replay(
    scenarios: Sequence[Scenario],
    settings: Settings,
    *,
    runs: int,
    channels: Sequence[ChannelKind] = (ChannelKind.TEXT,),
    open_runner: RunnerOpener = open_session_runner,
) -> list[Replay]:
    """Every scenario on every channel it can use, `runs` times; records in a temporary folder
    (read back before it is removed)."""
    replays = []
    with tempfile.TemporaryDirectory(prefix="intake-eval-") as scratch:
        records = Path(scratch)
        here = settings.model_copy(update={"data_dir": records, "fallback_data_dir": records})
        for run in range(1, runs + 1):
            for scenario in scenarios:
                for channel in channels:
                    if channel is ChannelKind.VOICE and scenario.spoken is None:
                        continue
                    result = await run_scenario(
                        scenario, here, channel=channel, open_runner=open_runner
                    )
                    replays.append(Replay(run, result, await _stored(result)))
    return replays


async def _stored(result: ScenarioResult) -> ConversationRecord | None:
    if result.record_path is None:
        return None
    text = await asyncio.to_thread(Path(result.record_path).read_text, encoding="utf-8")
    return ConversationRecord.model_validate_json(text)


async def run_conversation(
    scenarios: Sequence[Scenario],
    settings: Settings,
    *,
    runs: int = 1,
    channels: Sequence[ChannelKind] = (ChannelKind.TEXT,),
    open_runner: RunnerOpener = open_session_runner,
) -> SuiteResult:
    replays = await replay(
        scenarios, settings, runs=runs, channels=channels, open_runner=open_runner
    )
    held = [r for r in replays if r.result.outcome is not Outcome.SKIPPED]
    if not held:
        return skipped_suite(SUITE, replays)
    records = [r.record for r in held if r.record is not None]
    return SuiteResult(
        suite=SUITE,
        cases=len(held),
        metrics=[
            share(
                "success_rate",
                "Scenario success",
                [r.result.outcome is Outcome.PASSED for r in held],
            ),
            Metric(
                key="mean_customer_turns",
                label="Customer turns per conversation",
                value=mean(r.result.customer_turns for r in held) if held else None,
                unit=Unit.SCORE,
            ),
            *conversation_metrics(records),
            _cannot_provide_rate(records),
        ],
        tables=[per_scenario_table(held)],
        failures=[
            CaseFailure(case=r.label, detail="; ".join(r.result.problems), record=r.record)
            for r in held
            if r.result.outcome is Outcome.FAILED
        ],
    )


def skipped_suite(suite: str, replays: Sequence[Replay]) -> SuiteResult:
    """No run could start: the suite is skipped with the runner's labelled reason."""
    reason = replays[0].result.problems[0] if replays else "no scenario to run"
    return SuiteResult.skipped(suite, reason)


def conversation_metrics(records: Sequence[ConversationRecord]) -> list[Metric]:
    """Rates over stored records: refused values (each one is re-asked), malformed tool calls,
    replies offering a lookup the prompt forbids, and reply latency."""
    turns = sum(_customer_turns(r) for r in records)
    malformed = sum(e.kind == ProblemKind.MALFORMED_TOOL_CALL for r in records for e in r.errors)
    latencies = [t.latency_ms for r in records for t in r.turns if t.latency_ms is not None]
    return [
        Metric(
            key="mean_reasks",
            label="Refused values (re-asks) per conversation",
            value=_mean([sum(not e.accepted for e in r.field_events) for r in records]),
            unit=Unit.SCORE,
        ),
        Metric(
            key="tool_call_error_rate",
            label="Malformed tool calls per customer turn",
            value=malformed / turns if turns else None,
            unit=Unit.RATE,
            detail=f"{malformed}/{turns} customer turns",
        ),
        share(
            "lookup_offer_rate",
            "Conversations offering a lookup (forbidden)",
            [any(offers_lookup(t.text) for t in _agent_turns(r)) for r in records],
        ),
        share(
            "guard_rate",
            "Conversations where a reply guard replaced a model reply",
            [any(e.kind in REPLY_GUARDS for e in r.errors) for r in records],
        ),
        Metric(
            key="mean_reply_ms",
            label="Mean reply latency",
            value=_mean(latencies),
            unit=Unit.MS,
        ),
    ]


def _customer_turns(record: ConversationRecord) -> int:
    return sum(t.role is Speaker.CUSTOMER for t in record.turns)


def _agent_turns(record: ConversationRecord) -> list[Turn]:
    return [t for t in record.turns if t.role is Speaker.AGENT]


def _mean(values: Sequence[float]) -> float | None:
    return mean(values) if values else None


def _cannot_provide_rate(records: Sequence[ConversationRecord]) -> Metric:
    """Of the incomplete closes, how many the model chose (`end_conversation(cannot_provide)`)
    rather than code's re-ask cap."""
    incomplete = [r for r in records if r.status is ConversationStatus.INCOMPLETE]
    chosen = sum(r.close_reason is CloseReason.CANNOT_PROVIDE for r in incomplete)
    return Metric(
        key="cannot_provide_rate",
        label="Incomplete closes chosen by the model (cannot_provide)",
        value=chosen / len(incomplete) if incomplete else None,
        unit=Unit.RATE,
        detail=f"{chosen}/{len(incomplete)} incomplete closes",
    )


def per_scenario_table(replays: Sequence[Replay]) -> Table:
    """Pass count, mean turns and mean reply latency per scenario and channel."""
    groups: dict[tuple[str, str], list[ScenarioResult]] = {}
    for r in replays:
        groups.setdefault((r.result.scenario, r.result.channel), []).append(r.result)
    rows = []
    for (scenario, channel), results in groups.items():
        passed = sum(x.outcome is Outcome.PASSED for x in results)
        replies = [x.reply_ms for x in results if x.reply_ms is not None]
        rows.append(
            [
                scenario,
                channel,
                f"{passed}/{len(results)}",
                f"{mean(x.customer_turns for x in results):.1f}",
                f"{mean(replies):.0f}" if replies else "-",
            ]
        )
    return Table(
        title="Per scenario",
        columns=["scenario", "channel", "passed", "turns", "reply_ms"],
        rows=rows,
    )
