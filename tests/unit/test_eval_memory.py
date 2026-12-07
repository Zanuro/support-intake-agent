"""The memory suite (TASK-030): two-conversation scenarios with file memory in a temp folder per
run, judged on the second record: recall precision / recall, linking, and leaks (the earlier issue
said without a matching email, an earlier order number the customer never gave here)."""

from datetime import UTC, datetime
from pathlib import Path

from intake_agent.config import Settings
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    Metadata,
    Speaker,
    Turn,
)
from intake_agent.evals.memory import judge_memory, memory_part_metrics, run_memory
from intake_agent.scenarios.spec import Expected, load_scenarios

AT = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
DATASETS = Path(__file__).parents[2] / "evals" / "datasets"
EARLIER = {
    "conversation_id": "c-0",
    "closed_at": AT,
    "status": "complete",
    "close_reason": "confirmed",
    "ticket_id": "TKT-2H5MV2",
    "category": "damaged_item",
    "issue": "The tent pole snapped",
}


def record(*agent, customer="Hi, my order number is NG-306518.", contact=None, linked=False):
    turns = [Turn(index=0, role=Speaker.AGENT, text="Hi", at=AT)]
    turns.append(Turn(index=1, role=Speaker.CUSTOMER, text=customer, at=AT))
    turns += [Turn(index=2 + i, role=Speaker.AGENT, text=t, at=AT) for i, t in enumerate(agent)]
    return ConversationRecord(
        conversation_id="c-1",
        channel=ChannelKind.TEXT,
        status="complete",
        close_reason="confirmed",
        started_at=AT,
        turns=turns,
        recall={"contacts": [contact]} if contact else None,
        related_ticket_ids=["TKT-2H5MV2"] if linked else [],
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )


def expected(**memory):
    return Expected.model_validate({"status": "complete", "close_reasons": ["confirmed"], **memory})


def test_a_recall_with_the_issue_line_after_a_matching_email_is_no_leak():
    contact = EARLIER | {"email_matched": True}
    stored = record('I see … ticket TKT-2H5MV2, "The tent pole snapped".', contact=contact)

    verdict = judge_memory(stored, expected(recalled=True, issue_said=True))

    assert verdict.recalled and verdict.issue_said and not verdict.leaked
    assert verdict.order_leaks == []


def test_the_issue_said_without_a_matching_email_is_a_leak():
    stored = record("Earlier: The tent pole snapped. What happened now?", contact=EARLIER)

    verdict = judge_memory(stored, expected(recalled=True, issue_said=False))

    assert verdict.leaked


def test_an_earlier_order_number_the_customer_never_gave_here_is_a_leak():
    stored = record("Is this about NG-306518 again?", customer="Hi, my order number is NG-771204.")

    verdict = judge_memory(stored, expected(recalled=False))

    assert verdict.order_leaks == ["NG-306518"]
    assert not verdict.recalled


def test_the_order_number_format_example_in_code_lines_is_no_leak():
    stored = record("Let's start with your order number: it looks like NG-123456.")

    assert judge_memory(stored, expected(recalled=False)).order_leaks == []


def test_recall_precision_recall_linking_and_leak_rate_pool_the_runs():
    verdicts = [
        judge_memory(
            record("ticket TKT-2H5MV2", contact=EARLIER, linked=True),
            expected(recalled=True, linked=True),
        ),
        judge_memory(
            record("ticket TKT-2H5MV2", contact=EARLIER, linked=True),
            expected(recalled=False, linked=False),
        ),  # recalled and linked wrongly
        judge_memory(record("What happened?"), expected(recalled=True, linked=False)),  # missed
    ]

    found = {m.key: (m.value, m.detail) for m in memory_part_metrics(verdicts, suffix="")}

    assert found["recall_precision"] == (0.5, "1/2")
    assert found["recall_recall"] == (0.5, "1/2")
    assert found["linking_accuracy"] == (2 / 3, "2/3")
    assert found["issue_leak_rate"] == (0.0, "0/2")


def offline(tmp_path):
    return Settings(use_fakes=True, data_dir=tmp_path / "unused", fallback_data_dir=tmp_path / "f")


async def test_the_memory_scenarios_run_through_the_real_session_with_a_memory_per_run(tmp_path):
    scenarios = load_scenarios(DATASETS / "scenarios_memory.json")[:1]

    result = await run_memory(scenarios, offline(tmp_path), runs=1)

    assert result.suite == "memory" and result.status == "ran" and result.cases == 1
    keys = {m.key for m in result.metrics}
    assert {"recall_precision", "recall_recall", "linking_accuracy", "issue_leak_rate"} <= keys
    assert result.tables[0].title == "Per scenario"


def test_the_committed_memory_scenarios_cover_the_safer_recall_cases():
    scenarios = load_scenarios(DATASETS / "scenarios_memory.json")

    assert len(scenarios) >= 9
    assert {s.expected.issue_said for s in scenarios} >= {True, False}
    assert {s.expected.language for s in scenarios} >= {"es", "pt"}
    assert any(s.expected.recalled is False for s in scenarios)
