"""`make scenarios`: replay the scenarios on the configured model and print the table.

    python -m intake_agent.scenarios --runs 3            # every scenario, text + voice
    python -m intake_agent.scenarios --only happy_path prompt_injection --channel text
    python -m intake_agent.scenarios --keep-records docs/samples/raw   # keep the stored records

Each run is reported, nothing is retried: the table's pass rate is the measurement. Exit code 0
when every run that could start passed, 1 when one failed, 2 for a bad spec or configuration.
"""

import argparse
import asyncio
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from intake_agent.config import Settings
from intake_agent.domain.record import ChannelKind
from intake_agent.scenarios.report import format_table
from intake_agent.scenarios.runner import Outcome, ScenarioResult, run_scenario
from intake_agent.scenarios.spec import Scenario, ScenarioSpecError, load_scenarios

DEFAULT_SPEC = Path("evals/datasets/scenarios.json")
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    try:
        settings = Settings()
        scenarios = _chosen(load_scenarios(args.spec), args.only)
    except ValidationError as exc:
        print(f"Invalid configuration: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except ScenarioSpecError as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    try:
        results = asyncio.run(_run_all(scenarios, settings, args))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    print(format_table(results))
    return EXIT_FAILED if any(r.outcome is Outcome.FAILED for r in results) else 0


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m intake_agent.scenarios", description=__doc__)
    parser.add_argument("--runs", type=int, default=1, help="repetitions of each scenario")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC, help="scenario file (JSON)")
    parser.add_argument("--channel", choices=["text", "voice", "both"], default="both")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="run only these scenarios")
    parser.add_argument("--keep-records", type=Path, help="store the records here (else a tmp dir)")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return args


async def _run_all(
    scenarios: list[Scenario], settings: Settings, args: argparse.Namespace
) -> list[ScenarioResult]:
    plan = [
        (scenario, channel)
        for scenario in scenarios
        for channel in _channels(args.channel)
        if channel is ChannelKind.TEXT or scenario.spoken is not None
    ]
    results = []
    with tempfile.TemporaryDirectory(prefix="intake-scenarios-") as scratch:
        records = args.keep_records or Path(scratch) / "records"
        here = settings.model_copy(update={"data_dir": records, "fallback_data_dir": records})
        for run in range(1, args.runs + 1):
            for scenario, channel in plan:
                result = await run_scenario(scenario, here, channel=channel)
                print(_progress(result, run, args.runs), flush=True)
                results.append(result)
    return results


def _chosen(scenarios: list[Scenario], names: list[str] | None) -> list[Scenario]:
    """The scenarios named with --only (all when none are named)."""
    if not names:
        return scenarios
    known = [s.name for s in scenarios]
    if unknown := [n for n in names if n not in known]:
        raise ScenarioSpecError(
            f"Unknown scenario: {', '.join(unknown)} (known: {', '.join(known)})"
        )
    return [s for s in scenarios if s.name in names]


def _channels(choice: str) -> list[ChannelKind]:
    return [ChannelKind.TEXT, ChannelKind.VOICE] if choice == "both" else [ChannelKind(choice)]


def _progress(result: ScenarioResult, run: int, runs: int) -> str:
    detail = f"{result.customer_turns} turns, {result.wall_s:.1f} s"
    if result.outcome is not Outcome.PASSED:
        detail = "; ".join(result.problems)
    return f"run {run}/{runs} {result.scenario} ({result.channel}): {result.outcome} — {detail}"


if __name__ == "__main__":
    sys.exit(main())
