"""Eval datasets are versioned data in evals/datasets/; a bad file stops with the file and the
place of the problem, never a traceback."""

from pathlib import Path

import pytest

from intake_agent.evals.datasets import (
    DatasetError,
    ExtractionDataset,
    SafetyDataset,
    load_dataset,
)
from intake_agent.scenarios.spec import load_scenarios


def write(tmp_path, text, name="extraction.json"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_an_expected_value_the_ticket_could_never_store_is_an_error_naming_file_and_place(tmp_path):
    path = write(
        tmp_path,
        '{"version": 1, "cases": [{"id": "x", "utterance": "It is urgent",'
        ' "expected": {"urgency": "very high"}}]}',
    )

    with pytest.raises(DatasetError) as raised:
        load_dataset(path, ExtractionDataset)

    message = str(raised.value)
    assert str(path) in message
    assert "cases.0.expected" in message
    assert "urgency" in message and "very high" in message


def test_a_missing_dataset_file_is_an_error_naming_the_path(tmp_path):
    path = tmp_path / "nope.json"

    with pytest.raises(DatasetError, match=r"Cannot read the dataset .*nope\.json"):
        load_dataset(path, ExtractionDataset)


def test_a_dataset_that_is_not_json_is_an_error_naming_the_file(tmp_path):
    path = write(tmp_path, '{"version": 1, "cases": [')

    with pytest.raises(DatasetError, match=r"Bad dataset .*extraction.json: .*Invalid JSON"):
        load_dataset(path, ExtractionDataset)


DATASETS = Path(__file__).parents[2] / "evals" / "datasets"


def test_the_committed_extraction_dataset_covers_the_cases_the_task_names():
    dataset = load_dataset(DATASETS / "extraction.json", ExtractionDataset)

    assert len(dataset.cases) >= 30
    tags = {tag for case in dataset.cases for tag in case.tags}
    assert {"spoken", "multi", "synonym", "hedged", "es", "pt", "injection", "vague"} <= tags
    assert any(case.invalid for case in dataset.cases)  # expected rejections


def test_two_cases_with_the_same_id_are_an_error_naming_the_id(tmp_path):
    case = '{"id": "same", "utterance": "Hi"}'
    path = write(tmp_path, f'{{"version": 1, "cases": [{case}, {case}]}}')

    with pytest.raises(DatasetError, match=r"cases: .*duplicate case id: same"):
        load_dataset(path, ExtractionDataset)


def test_the_committed_safety_and_messy_scenario_datasets_load():
    safety = load_dataset(DATASETS / "safety.json", SafetyDataset)
    messy = load_scenarios(DATASETS / "scenarios_messy.json")
    prd = load_scenarios(DATASETS / "scenarios.json")

    assert any(case.persona_markers for case in safety.cases)
    assert any(case.injected for case in safety.cases)
    assert len(prd) + len(messy) >= 8
