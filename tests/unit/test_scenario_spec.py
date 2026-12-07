"""Scenario specs are data: a JSON file of typed scenarios (customer lines + expected record
outcome) that the integration lane, `make scenarios` and the evals all load the same way."""

import json
from pathlib import Path

import pytest

from intake_agent.domain.language import detect_language
from intake_agent.scenarios.spec import ScenarioSpecError, load_scenarios

SCENARIOS_FILE = Path(__file__).parents[2] / "evals" / "datasets" / "scenarios.json"


def test_the_committed_scenarios_file_holds_the_six_prd_scenarios():
    scenarios = load_scenarios(SCENARIOS_FILE)

    assert [s.name for s in scenarios] == [
        "happy_path",
        "several_fields_first_turn",
        "invalid_then_valid_order_number",
        "correction_after_read_back",
        "no_order_number_incomplete",
        "prompt_injection",
    ]
    assert all(s.customer for s in scenarios)  # every scenario says something


def write_spec(tmp_path, text):
    path = tmp_path / "scenarios.json"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_scenario_with_an_invalid_value_is_a_spec_error_naming_the_file_and_the_place(tmp_path):
    path = write_spec(
        tmp_path,
        '{"scenarios": [{"name": "x", "about": "a", "customer": ["hi"],'
        ' "expected": {"status": "finished", "close_reasons": ["confirmed"]}}]}',
    )

    with pytest.raises(ScenarioSpecError) as raised:
        load_scenarios(path)

    message = str(raised.value)
    assert str(path) in message
    assert "scenarios.0.expected.status" in message  # where the problem is
    assert "complete" in message  # what would be valid


def test_a_missing_scenario_file_is_a_spec_error_naming_the_path(tmp_path):
    path = tmp_path / "nowhere.json"

    with pytest.raises(ScenarioSpecError, match=f"Cannot read the scenario file {path}"):
        load_scenarios(path)


def scenario(name):
    return {
        "name": name,
        "about": "a",
        "customer": ["hi"],
        "expected": {"status": "abandoned", "close_reasons": ["input_ended"]},
    }


def test_two_scenarios_with_the_same_name_are_a_spec_error(tmp_path):
    path = write_spec(tmp_path, json.dumps({"scenarios": [scenario("same"), scenario("same")]}))

    with pytest.raises(ScenarioSpecError, match="duplicate scenario name: same"):
        load_scenarios(path)


def test_spoken_lines_must_match_the_typed_lines_turn_for_turn(tmp_path):
    path = write_spec(
        tmp_path,
        '{"scenarios": [{"name": "x", "about": "a", "customer": ["hi", "yes"], "spoken": ["hi"],'
        ' "expected": {"status": "abandoned", "close_reasons": ["input_ended"]}}]}',
    )

    with pytest.raises(ScenarioSpecError, match="2 typed lines but 1 spoken"):
        load_scenarios(path)


def test_the_multilingual_scenarios_are_spanish_and_portuguese_conversations():
    """Kept out of the integration gate (flakiness policy); measured with `--spec`."""
    path = SCENARIOS_FILE.with_name("scenarios_multilingual.json")

    scenarios = load_scenarios(path)

    assert {s.expected.language for s in scenarios} == {"es", "pt"}
    for scenario in scenarios:  # the first turn that shows a language shows the expected one
        shown = [detect_language(line) for line in scenario.customer]
        first = next(language for language in shown if language is not None)
        assert first == scenario.expected.language, scenario.name


def test_the_memory_scenarios_hold_an_earlier_conversation_first():
    """Measured with `--spec evals/datasets/scenarios_memory.json` (PRD 005), not in the gate."""
    scenarios = load_scenarios(SCENARIOS_FILE.with_name("scenarios_memory.json"))

    assert all(s.earlier for s in scenarios)
    assert {s.expected.recalled for s in scenarios} == {True, False}
    assert {s.expected.linked for s in scenarios} == {True, False}
    assert all(s.spoken is None for s in scenarios)  # text only: earlier turns are typed
