"""The report writer is pure: an eval run in, Markdown out."""

from intake_agent.evals.report import render_comparison, render_report
from intake_agent.evals.results import CaseFailure, EvalRun, Metric, SuiteResult, Table, Unit


def run(setting="qwen3:8b", suites=()):
    return EvalRun(
        setting=setting,
        date="2026-12-05",
        commit="abc1234",
        machine="arm64 macOS",
        duration_s=61.5,
        settings={"llm_model": setting, "stt_model": "small"},
        suites=list(suites),
    )


EXTRACTION = SuiteResult(
    suite="extraction",
    cases=2,
    metrics=[
        Metric(key="micro_f1", label="Extraction F1", value=0.9265, unit=Unit.SCORE),
        Metric(
            key="case_accuracy", label="Cases fully right", value=0.5, unit=Unit.RATE, detail="1/2"
        ),
    ],
    tables=[Table(title="Per field", columns=["field", "F1"], rows=[["urgency", "0.67"]])],
    failures=[CaseFailure(case="wrong", detail="urgency: stored 'critical', expected 'high'")],
)


def test_the_report_names_setting_commit_and_settings_and_shows_each_suite_with_its_failures():
    report = render_report(run(suites=[EXTRACTION]))

    assert report.startswith("# Eval report: qwen3:8b (2026-12-05)")
    assert "abc1234" in report
    assert "| stt_model | small |" in report
    assert "| Extraction F1 | 0.93 |  |" in report
    assert "| Cases fully right | 50% | 1/2 |" in report
    assert "| urgency | 0.67 |" in report
    assert "- `wrong`: urgency: stored 'critical', expected 'high'" in report


def test_a_skipped_suite_shows_its_labelled_reason_and_notes_are_listed():
    skipped = SuiteResult.unavailable("speech", "Whisper weights missing. Fix: run online once")
    noted = EXTRACTION.model_copy(update={"notes": ["urgency is guessed without a hint"]})

    report = render_report(run(suites=[noted, skipped]))

    assert "**Skipped:** local model runtime unavailable — Whisper weights missing." in report
    assert "- urgency is guessed without a hint" in report


def test_two_settings_give_a_side_by_side_table_of_every_metric():
    small = EXTRACTION.model_copy(
        update={
            "metrics": [
                Metric(key="micro_f1", label="Extraction F1", value=0.81, unit=Unit.SCORE),
                Metric(
                    key="case_accuracy",
                    label="Cases fully right",
                    value=0.25,
                    unit=Unit.RATE,
                    detail="1/4",
                ),
            ]
        }
    )
    speech = SuiteResult.unavailable("speech", "no weights")

    table = render_comparison(
        [run("qwen3:8b", [EXTRACTION, speech]), run("qwen3:4b", [small, speech])]
    )

    assert "| suite | metric | qwen3:8b | qwen3:4b |" in table
    assert "| extraction | Extraction F1 | 0.93 | 0.81 |" in table
    assert "| extraction | Cases fully right | 50% (1/2) | 25% (1/4) |" in table
    assert "| speech | (suite) | skipped | skipped |" in table
