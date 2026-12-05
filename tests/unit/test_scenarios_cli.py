"""`make scenarios` runs `python -m intake_agent.scenarios`: here offline with the Fake model, so
the real entry point, factory, session and record check run without a model runtime."""

import json
import os
import subprocess
import sys


def run_scenarios(tmp_path, *args, **env):
    return subprocess.run(
        [sys.executable, "-m", "intake_agent.scenarios", *args],
        capture_output=True,
        text=True,
        cwd=tmp_path,  # no .env here: only the variables below apply
        env={**os.environ, "INTAKE_USE_FAKES": "true", **env},
        timeout=60,
    )


def test_a_bad_scenario_file_stops_with_a_clear_message_and_no_traceback(tmp_path):
    spec = tmp_path / "scenarios.json"
    spec.write_text('{"scenarios": []}')

    result = run_scenarios(tmp_path, "--spec", str(spec))

    assert result.returncode == 2
    assert f"Bad scenario file {spec}: scenarios: List should have at least 1 item" in result.stderr
    assert "Traceback" not in result.stderr


def scenario(name, urgency_said="asap", urgency="high"):
    return {
        "name": name,
        "about": "One field per turn for the Fake model, then yes.",
        "customer": [
            "NG-123456",
            "The tent pole snapped on first use",
            "broken",
            urgency_said,
            "yes",
        ],
        "expected": {
            "status": "complete",
            "close_reasons": ["confirmed"],
            "fields": {"order_number": "NG-123456", "urgency": urgency},
        },
    }


def write_spec(tmp_path, *scenarios):
    spec = tmp_path / "scenarios.json"
    spec.write_text(json.dumps({"scenarios": list(scenarios)}))
    return spec


def test_runs_are_repeated_and_summed_up_in_the_table_and_records_go_to_a_temporary_folder(
    tmp_path,
):
    spec = write_spec(tmp_path, scenario("fake_path"))

    result = run_scenarios(tmp_path, "--spec", str(spec), "--runs", "2", "--channel", "text")

    assert result.returncode == 0, result.stderr
    assert "run 2/2 fake_path (text): passed" in result.stdout
    row = next(line for line in result.stdout.splitlines() if line.startswith("fake_path"))
    assert row.split()[:4] == ["fake_path", "text", "2/2", "5.0"]
    assert "success rate: 2/2 runs passed (100%) on fake-scripted" in result.stdout
    assert not (tmp_path / "data").exists()  # no runtime JSON left in the working folder


def test_a_failed_run_is_reported_with_its_mismatch_and_sets_the_exit_code(tmp_path):
    spec = write_spec(tmp_path, scenario("fake_path", urgency_said="no rush", urgency="high"))

    result = run_scenarios(tmp_path, "--spec", str(spec), "--channel", "text")

    assert result.returncode == 1
    assert "fake_path (text) run 1: urgency: 'low', expected 'high'" in result.stdout
    assert "Traceback" not in result.stderr


def test_only_runs_the_named_scenarios_and_an_unknown_name_is_a_usage_error(tmp_path):
    spec = write_spec(tmp_path, scenario("first"), scenario("second"))

    chosen = run_scenarios(tmp_path, "--spec", str(spec), "--channel", "text", "--only", "second")
    unknown = run_scenarios(tmp_path, "--spec", str(spec), "--only", "third")

    assert "second (text): passed" in chosen.stdout
    assert "first" not in chosen.stdout
    assert unknown.returncode == 2
    assert "Unknown scenario: third (known: first, second)" in unknown.stderr


def test_zero_runs_is_a_usage_error(tmp_path):
    result = run_scenarios(tmp_path, "--runs", "0")

    assert result.returncode == 2
    assert "--runs must be at least 1" in result.stderr
