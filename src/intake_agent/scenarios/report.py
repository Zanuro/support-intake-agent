"""The scenario table `make scenarios` prints (pure formatting)."""

from collections.abc import Sequence
from statistics import mean

from intake_agent.domain.record import ChannelKind
from intake_agent.scenarios.runner import Outcome, ScenarioResult

COLUMNS = ("scenario", "channel", "passed", "turns", "reply_ms", "wall_s", "model")
WIDTHS = (34, 8, 7, 6, 9, 7, 0)


def format_table(results: Sequence[ScenarioResult]) -> str:
    """One row per scenario and channel, the overall success rate, then failures and skips."""
    groups = _grouped(results)
    rows = [_row(COLUMNS)] + [_row(_summary(runs)) for runs in groups.values()]
    lines = [*rows, "", _success_rate(results), *_failures(groups)]
    return "\n".join(lines)


type GroupKey = tuple[str, ChannelKind]


def _grouped(results: Sequence[ScenarioResult]) -> dict[GroupKey, list[ScenarioResult]]:
    """Runs of the same scenario on the same channel, in first-run order."""
    groups: dict[GroupKey, list[ScenarioResult]] = {}
    for result in results:
        groups.setdefault((result.scenario, result.channel), []).append(result)
    return groups


def _summary(runs: list[ScenarioResult]) -> tuple[str, ...]:
    held = [r for r in runs if r.outcome is not Outcome.SKIPPED]
    first = runs[0]
    if not held:
        return (first.scenario, first.channel, "skipped", "-", "-", "-", first.model)
    passed = sum(r.outcome is Outcome.PASSED for r in held)
    replies = [r.reply_ms for r in held if r.reply_ms is not None]
    return (
        first.scenario,
        first.channel,
        f"{passed}/{len(held)}",
        f"{mean(r.customer_turns for r in held):.1f}",
        str(round(mean(replies))) if replies else "-",
        f"{mean(r.wall_s for r in held):.1f}",
        first.model,
    )


def _row(cells: Sequence[str]) -> str:
    return " ".join(cell.ljust(width) for cell, width in zip(cells, WIDTHS, strict=True)).rstrip()


def _success_rate(results: Sequence[ScenarioResult]) -> str:
    held = [r for r in results if r.outcome is not Outcome.SKIPPED]
    skipped = len(results) - len(held)
    passed = sum(r.outcome is Outcome.PASSED for r in held)
    models = ", ".join(sorted({r.model for r in results}))
    rate = f"{passed}/{len(held)} runs passed ({passed / len(held):.0%})" if held else "no runs"
    return f"success rate: {rate} on {models}" + (f"; {skipped} skipped" if skipped else "")


def _failures(groups: dict[GroupKey, list[ScenarioResult]]) -> list[str]:
    """Each failed or skipped run with its reasons, numbered within its scenario."""
    lines = []
    for (scenario, channel), runs in groups.items():
        for number, run in enumerate(runs, start=1):
            if run.outcome is not Outcome.PASSED:
                reasons = "; ".join(run.problems)
                lines.append(f"  {scenario} ({channel}) run {number}: {reasons}")
    return ["", "not passed:", *lines] if lines else []
