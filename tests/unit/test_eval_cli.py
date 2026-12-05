"""`make eval` = `python -m intake_agent.evals`: runs the suites and writes the dated report and
its JSON; a bad dataset stops with the file and the place, exit code 2, no traceback."""

import shutil
from datetime import date
from pathlib import Path

from intake_agent.evals.__main__ import main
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
    assert sorted(p.name for p in out.iterdir()) == [
        f"{today}-comparison.md",
        f"{today}-qwen3-4b.json",
        f"{today}-qwen3-4b.md",
        f"{today}-qwen3-8b.json",
        f"{today}-qwen3-8b.md",
    ]
    stored = EvalRun.model_validate_json((out / f"{today}-qwen3-8b.json").read_text())
    assert [s.suite for s in stored.suites] == ["extraction", "summary"]
    assert (
        "| suite | metric | qwen3:8b | qwen3:4b |" in (out / f"{today}-comparison.md").read_text()
    )
