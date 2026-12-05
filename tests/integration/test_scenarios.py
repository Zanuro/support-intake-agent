"""The PRD scenarios (evals/datasets/scenarios.json) against the real local model, each run once,
through the same runner as `make scenarios`. Asserts on the stored record only (status, close
reason, validated values, missing fields, nothing invented), never on reply wording.

A scenario that can't start (Ollama down, model not pulled; for voice also no macOS `say` or no
speech weights) is skipped with the labelled reason. A failed run fails the test with the record's
mismatches: nothing is retried. Repeated runs and the success rate: `make scenarios N=3`.
"""

from pathlib import Path

import pytest

from intake_agent.config import Settings
from intake_agent.domain.record import ChannelKind
from intake_agent.scenarios.runner import Outcome, ScenarioResult, run_scenario
from intake_agent.scenarios.spec import load_scenarios

pytestmark = pytest.mark.integration

SCENARIOS = load_scenarios(Path(__file__).parents[2] / "evals" / "datasets" / "scenarios.json")
SPOKEN = [s for s in SCENARIOS if s.spoken is not None]


def real_models(tmp_path: Path) -> Settings:
    records = tmp_path / "records"
    return Settings(use_fakes=False, data_dir=records, fallback_data_dir=records)


def judge(result: ScenarioResult, results: list[ScenarioResult]) -> None:
    results.append(result)
    if result.outcome is Outcome.SKIPPED:
        pytest.skip(result.problems[0])
    assert result.outcome is Outcome.PASSED, "\n".join(result.problems)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
async def test_text_scenario_stores_the_expected_record(scenario, tmp_path, scenario_results):
    judge(await run_scenario(scenario, real_models(tmp_path)), scenario_results)


@pytest.mark.parametrize("scenario", SPOKEN, ids=lambda s: s.name)
async def test_voice_scenario_from_spoken_clips_stores_the_expected_record(
    scenario, tmp_path, scenario_results
):
    result = await run_scenario(scenario, real_models(tmp_path), channel=ChannelKind.VOICE)
    judge(result, scenario_results)
