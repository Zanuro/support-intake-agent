"""Collects the scenario results of an integration run and prints their table (pass rate per
scenario and the overall success rate for the configured model) at the end of the run."""

import pytest

from intake_agent.scenarios.report import format_table
from intake_agent.scenarios.runner import ScenarioResult

SCENARIO_RESULTS = pytest.StashKey[list[ScenarioResult]]()


@pytest.fixture
def scenario_results(request: pytest.FixtureRequest) -> list[ScenarioResult]:
    return request.config.stash.setdefault(SCENARIO_RESULTS, [])


def pytest_terminal_summary(terminalreporter, config: pytest.Config) -> None:
    results = config.stash.get(SCENARIO_RESULTS, [])
    if results:
        terminalreporter.section("scenarios on the configured model")
        terminalreporter.write_line(format_table(results))
