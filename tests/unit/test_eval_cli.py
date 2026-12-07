"""`make eval` = `python -m intake_agent.evals`: runs the suites and writes the dated report and
its JSON; a bad dataset stops with the file and the place, exit code 2, no traceback."""

import shutil
from datetime import date
from pathlib import Path

from intake_agent.evals.__main__ import main, report_tag, write_reports
from intake_agent.evals.harness import SUITES
from intake_agent.evals.results import EvalRun

ROOT = Path(__file__).parents[2]


def repo_copy(tmp_path):
    """The datasets and clips the suites read, in a scratch repository root."""
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "evals", root / "evals")
    shutil.copytree(ROOT / "docs" / "samples", root / "docs" / "samples")
    return root


def test_a_bad_dataset_stops_before_any_suite_with_the_file_and_place(tmp_path, capsys):
    root = repo_copy(tmp_path)
    (root / "evals" / "datasets" / "speech.json").write_text('{"version": 1, "clips": []}')

    code = main(["--root", str(root), "--out", str(tmp_path / "out")])

    assert code == 2
    err = capsys.readouterr().err
    assert "speech.json" in err and "clips" in err
    assert "Traceback" not in err
    assert not (tmp_path / "out").exists()


def test_two_models_write_a_dated_report_and_json_each_plus_the_comparison(tmp_path, monkeypatch):
    monkeypatch.setenv("INTAKE_USE_FAKES", "true")  # offline: the factory's Fakes play the models
    root, out = repo_copy(tmp_path), tmp_path / "out"

    code = main(
        [
            "--root",
            str(root),
            "--out",
            str(out),
            "--suite",
            "extraction",
            "summary",
            "--models",
            "qwen3:8b",
            "qwen3:4b",
            "--no-voice",
        ]
    )

    assert code == 0
    today = date.today().isoformat()
    # a run of some suites is named after them, so it never overwrites the day's full report
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        f"{today}-comparison-extraction-summary.md",
        f"{today}-qwen3-4b-extraction-summary.json",
        f"{today}-qwen3-4b-extraction-summary.md",
        f"{today}-qwen3-8b-extraction-summary.json",
        f"{today}-qwen3-8b-extraction-summary.md",
    ]
    stored = EvalRun.model_validate_json(
        (out / f"{today}-qwen3-8b-extraction-summary.json").read_text()
    )
    assert [s.suite for s in stored.suites] == ["extraction", "summary"]
    comparison = (out / f"{today}-comparison-extraction-summary.md").read_text()
    assert "| suite | metric | qwen3:8b | qwen3:4b |" in comparison


def test_a_run_of_every_suite_is_named_after_the_model_only(tmp_path):
    run = EvalRun(
        setting="qwen3:8b",
        date="2026-12-06",
        commit="abc",
        machine="m",
        duration_s=1.0,
        settings={},
        suites=[],
    )

    written = write_reports([run], tmp_path, suites=SUITES)

    assert [p.name for p in written] == ["2026-12-06-qwen3-8b.md", "2026-12-06-qwen3-8b.json"]
    assert report_tag(["language"]) == "language"
    assert report_tag(list(reversed(SUITES))) == ""


def test_failed_replay_retains_ticket_and_transcript(tmp_path):
    from intake_agent.domain.record import ConversationRecord
    from intake_agent.evals.results import CaseFailure, SuiteResult

    record = ConversationRecord.model_validate_json(
        (ROOT / "docs/samples/complete_all_fields.json").read_text()
    )
    suite = SuiteResult(
        suite="conversation",
        failures=[CaseFailure(case="correction", detail="wrong category", record=record)],
    )
    run = EvalRun(
        setting="test",
        date="2026-12-07",
        commit="abc",
        machine="m",
        duration_s=1,
        settings={},
        suites=[suite],
    )
    write_reports([run], tmp_path)
    assert any(
        ConversationRecord.model_validate_json(p.read_text()) == record
        for p in (tmp_path / "records").rglob("*.json")
    )
