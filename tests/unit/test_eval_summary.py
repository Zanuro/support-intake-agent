"""The summary suite re-summarises labelled records with the configured summary model and checks
deterministically which required facts and labelled key points the summary states."""

import json
from contextlib import asynccontextmanager
from pathlib import Path

from intake_agent.config import Settings
from intake_agent.domain.record import ConversationRecord
from intake_agent.evals.datasets import SummaryDataset
from intake_agent.evals.summary import required_facts, run_summary
from intake_agent.factory import Models
from intake_agent.llm import FakeChatModel

SAMPLES = Path(__file__).parents[2] / "docs" / "samples"


def sample(name):
    return ConversationRecord.model_validate_json((SAMPLES / name).read_text())


def test_required_facts_are_order_number_category_urgency_and_the_ticket_id_when_complete():
    assert required_facts(sample("complete_all_fields.json")) == [
        ["NG-731942"],
        ["damaged item"],
        ["high"],
        ["TKT-HY2X6K"],
    ]


def test_an_incomplete_record_needs_only_the_facts_it_has():
    record = sample("incomplete_no_order_number.json")

    facts = required_facts(record)

    assert ["NG-731942"] not in facts and all(not f[0].startswith("TKT-") for f in facts)
    assert facts == [[value] for value in _plain(record)]


def _plain(record):
    draft = record.draft
    values = [draft.category, draft.urgency]
    return [str(v).replace("_", " ") for v in values if v is not None]


async def test_coverage_pools_required_facts_and_labelled_points_and_a_bad_record_is_a_failure():
    dataset = SummaryDataset.model_validate(
        {
            "version": 1,
            "cases": [
                {
                    "id": "all_fields",
                    "record": "docs/samples/complete_all_fields.json",
                    "key_points": [["rain fly"], ["refund"]],
                },
                {"id": "gone", "record": "docs/samples/missing.json", "key_points": []},
            ],
        }
    )

    # The offline Fake summary repeats the ticket-detail lines: order number, what happened,
    # kind of problem, urgency, name and email. Intake restores the submitted ticket id.
    result = await run_summary(dataset, Settings(use_fakes=True), root=SAMPLES.parents[1])

    coverage = result.metric("coverage")
    assert (coverage.value, coverage.detail) == (5 / 6, "5/6")
    first, second = result.failures
    assert (first.case, first.detail) == ("all_fields", "missed: refund")
    assert second.case == "gone"
    assert second.detail.startswith(
        f"crashed: DatasetError: Cannot read the record {SAMPLES / 'missing.json'}"
    )


def models_with_summaries(*answers):
    @asynccontextmanager
    async def open_models(settings):
        yield Models(chat=FakeChatModel(), summary=FakeChatModel(summaries=list(answers)))

    return open_models


async def test_a_summary_inventing_an_id_is_counted_and_the_fallback_rate_reported():
    invented = json.dumps(
        {
            "summary": "Order NG-000001 arrived damaged.",
            "key_points": ["Order NG-000001"],
            "customer_goal": "A fix.",
            "next_action": "Follow up.",
        }
    )
    dataset = SummaryDataset.model_validate(
        {"version": 1, "cases": [{"id": "c", "record": "complete_all_fields.json"}]}
    )

    result = await run_summary(
        dataset, Settings(), root=SAMPLES, open_models=models_with_summaries(invented)
    )

    assert result.metric("invented_id_rate").detail == "1/1"
    assert result.metric("fallback_rate").detail == "1/1"
    assert "summary_ungrounded" in result.failures[-1].detail


async def test_fixed_rubric_scores_summary_separately_from_fact_coverage():
    dataset = SummaryDataset.model_validate(
        {"version": 1, "cases": [{"id": "sample", "record": "complete_all_fields.json"}]}
    )
    summary = json.dumps(
        {
            "summary": "The customer needs a repair.",
            "key_points": ["Tent damaged"],
            "customer_goal": "Repair",
            "next_action": "Inspect the tent",
        }
    )
    grade = json.dumps(
        {"faithful": True, "actionable": True, "complete": False, "professional_tone": True}
    )
    result = await run_summary(
        dataset, Settings(), root=SAMPLES, open_models=models_with_summaries(summary, grade)
    )
    assert result.metric("summary_judge").value == 0.75
    assert result.metric("coverage").value != 0.75
