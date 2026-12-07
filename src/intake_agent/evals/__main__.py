"""`make eval`: run the eval suites on the local models and write the dated reports.

    python -m intake_agent.evals                                  # all suites, configured model
    python -m intake_agent.evals --suite extraction               # one suite
    python -m intake_agent.evals --models qwen3:8b qwen3:4b       # + a side-by-side comparison
    python -m intake_agent.evals --stt-models small base --runs 3

Writes docs/evals/<date>-<model>.md and .json per chat model (and <date>-comparison.md with two
or more). A missing runtime or model skips the suites that need it, with the reason in the
report. Exit code 0 when the reports were written (failing cases are measurements, not errors),
2 for a bad dataset or setting, 130 on Ctrl-C.
"""

import argparse
import asyncio
import hashlib
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from intake_agent.config import Settings
from intake_agent.evals.datasets import DatasetError
from intake_agent.evals.harness import SUITES, Plan, run_evals
from intake_agent.evals.report import render_comparison, render_report
from intake_agent.evals.results import EvalRun
from intake_agent.scenarios.spec import ScenarioSpecError

EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"Invalid configuration: {exc}", file=sys.stderr)
        return EXIT_USAGE
    plan = Plan(
        models=args.models or [settings.llm_model],
        root=args.root,
        suites=args.suite or list(SUITES),
        stt_models=args.stt_models or [],
        runs=args.runs,
        voice=not args.no_voice,
    )
    try:
        runs = asyncio.run(run_evals(plan, settings, commit=_commit(args.root), progress=_progress))
    except (DatasetError, ScenarioSpecError) as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    for path in write_reports(runs, args.out, suites=plan.suites):
        print(f"wrote {path}")
    return 0


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m intake_agent.evals", description=__doc__)
    parser.add_argument("--suite", nargs="+", choices=SUITES, help="run only these suites")
    parser.add_argument("--models", nargs="+", metavar="MODEL", help="chat + summary models")
    parser.add_argument("--stt-models", nargs="+", metavar="SIZE", help="Whisper sizes to compare")
    parser.add_argument("--runs", type=int, default=1, help="repetitions of each scenario")
    parser.add_argument("--no-voice", action="store_true", help="skip the voice scenario runs")
    parser.add_argument("--root", type=Path, default=Path(), help="repository root")
    parser.add_argument("--out", type=Path, default=Path("docs/evals"), help="report folder")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return args


def _progress(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _commit(root: Path) -> str:
    """The short commit, "-dirty" when the working tree has changes; "unknown" without git."""
    try:
        head = _git(root, "rev-parse", "--short", "HEAD")
        dirty = _git(root, "status", "--porcelain")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{head}-dirty" if dirty else head


def _git(root: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *arguments], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def write_reports(
    runs: Sequence[EvalRun], out: Path, *, suites: Sequence[str] = SUITES
) -> list[Path]:
    """`<date>-<setting>.md` + `.json` per run, and `<date>-comparison.md` for two or more; a run
    of only some suites adds their names (`<date>-<setting>-language.md`), so it never overwrites
    the day's full report."""
    out.mkdir(parents=True, exist_ok=True)
    tag = report_tag(suites)
    suffix = f"-{tag}" if tag else ""
    written = []
    for run in runs:
        stem = f"{run.date}-{slug(run.setting)}{suffix}"
        saved = run.model_copy(deep=True)
        for suite in saved.suites:
            for index, failure in enumerate(suite.failures):
                if failure.record is None:
                    continue
                payload = failure.record.model_dump_json(indent=2) + "\n"
                digest = hashlib.sha256(payload.encode()).hexdigest()[:16]
                relative = (
                    Path("records")
                    / stem
                    / slug(suite.suite)
                    / f"{slug(failure.case)}-{digest}.json"
                )
                (out / relative.parent).mkdir(parents=True, exist_ok=True)
                _write(out / relative, payload)
                suite.failures[index] = failure.model_copy(
                    update={"record_path": relative.as_posix()}
                )
        written += [_write(out / f"{stem}.md", render_report(saved))]
        written += [_write(out / f"{stem}.json", saved.model_dump_json(indent=2) + "\n")]
    if len(runs) > 1:
        names = " vs ".join(run.setting for run in runs)
        text = f"# Eval comparison: {names} ({runs[0].date})\n\n{render_comparison(runs)}\n"
        written.append(_write(out / f"{runs[0].date}-comparison{suffix}.md", text))
    return written


def report_tag(suites: Sequence[str]) -> str:
    """'' for a run of every suite, else the suites' names joined ('extraction-summary')."""
    return "" if set(suites) >= set(SUITES) else "-".join(suites)


def slug(setting: str) -> str:
    """'qwen3:8b' → 'qwen3-8b' (safe in file names)."""
    return "".join(c if c.isalnum() or c in ".-" else "-" for c in setting)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


if __name__ == "__main__":
    sys.exit(main())
