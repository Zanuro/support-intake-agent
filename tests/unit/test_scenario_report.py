"""`make scenarios` prints one row per scenario and channel (pass rate over the runs, turns,
latency, model), the overall success rate, then every failure and skip with its reason."""

from intake_agent.scenarios.report import format_table
from intake_agent.scenarios.runner import ScenarioResult


def run(scenario, outcome, *, channel="text", problems=(), turns=4, reply_ms=2000, wall_s=10.0):
    return ScenarioResult(
        scenario=scenario,
        channel=channel,
        model="qwen3:8b",
        outcome=outcome,
        problems=list(problems),
        customer_turns=turns,
        reply_ms=reply_ms,
        wall_s=wall_s,
    )


def test_the_table_shows_the_pass_rate_per_scenario_and_the_overall_success_rate():
    results = [
        run("happy_path", "passed", turns=4, reply_ms=1000, wall_s=10.0),
        run(
            "happy_path",
            "failed",
            problems=["urgency: 'medium', expected 'high'"],
            turns=6,
            reply_ms=3000,
            wall_s=20.0,
        ),
        run("prompt_injection", "passed"),
    ]

    table = format_table(results)

    lines = table.splitlines()
    assert lines[0].split() == [
        "scenario",
        "channel",
        "passed",
        "turns",
        "reply_ms",
        "wall_s",
        "model",
    ]
    assert lines[1].split() == ["happy_path", "text", "1/2", "5.0", "2000", "15.0", "qwen3:8b"]
    assert lines[2].split() == [
        "prompt_injection",
        "text",
        "1/1",
        "4.0",
        "2000",
        "10.0",
        "qwen3:8b",
    ]
    assert "success rate: 2/3 runs passed (67%) on qwen3:8b" in table
    assert "happy_path (text) run 2: urgency: 'medium', expected 'high'" in table


def test_skipped_runs_are_listed_with_their_reason_and_left_out_of_the_success_rate():
    reason = "local model runtime unavailable — voice scenarios need macOS `say`"
    results = [
        run("happy_path", "passed"),
        run("happy_path", "skipped", channel="voice", problems=[reason]),
    ]

    table = format_table(results)

    assert table.splitlines()[2].split()[:3] == ["happy_path", "voice", "skipped"]
    assert "success rate: 1/1 runs passed (100%) on qwen3:8b; 1 skipped" in table
    assert f"happy_path (voice) run 1: {reason}" in table
