"""The conversation suite replays the scenario specs through the TASK-009 runner (the real
session from the factory; here the offline Fakes) and turns the stored records into rates."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime

from intake_agent.config import Settings
from intake_agent.domain.record import (
    ConversationRecord,
    ErrorEntry,
    FieldEvent,
    Metadata,
    Turn,
)
from intake_agent.evals.conversation import conversation_metrics, run_conversation
from intake_agent.factory import StartupError
from intake_agent.llm import ChatModelUnavailableError
from intake_agent.scenarios.spec import Expected, Scenario

FAKE_FRIENDLY = Scenario(
    name="fake_happy_path",
    about="One field per turn, then yes (the unscripted Fake asks in field order).",
    customer=[
        "NG-123456",
        "The tent pole snapped the first time I set it up",
        "broken",
        "asap",
        "yes",
    ],
    expected=Expected.model_validate(
        {
            "status": "complete",
            "close_reasons": ["confirmed"],
            "fields": {"order_number": "NG-123456", "urgency": "high"},
        }
    ),
)
WRONG_EXPECTATION = FAKE_FRIENDLY.model_copy(
    update={
        "name": "expects_incomplete",
        "expected": Expected.model_validate(
            {"status": "incomplete", "close_reasons": ["reask_cap"]}
        ),
    }
)


def offline(tmp_path):
    return Settings(use_fakes=True, data_dir=tmp_path / "unused", fallback_data_dir=tmp_path / "f")


async def test_the_success_rate_counts_runs_whose_stored_record_matched_and_lists_the_others(
    tmp_path,
):
    result = await run_conversation([FAKE_FRIENDLY, WRONG_EXPECTATION], offline(tmp_path), runs=2)

    assert result.cases == 4  # 2 scenarios x 2 runs
    success = result.metric("success_rate")
    assert (success.value, success.detail) == (0.5, "2/4")
    assert result.metric("mean_customer_turns").value == 5
    assert [f.case for f in result.failures] == [
        "expects_incomplete (text) run 1",
        "expects_incomplete (text) run 2",
    ]
    assert result.failures[0].detail.startswith("status: complete, expected incomplete")
    [per_scenario] = result.tables
    assert per_scenario.columns[:4] == ["scenario", "channel", "passed", "turns"]
    assert per_scenario.rows[0][:4] == ["fake_happy_path", "text", "2/2", "5.0"]


def opener_failing_with(error):
    @asynccontextmanager
    async def open_runner(settings):
        raise error
        yield  # an async generator, like the real one

    return open_runner


async def test_a_missing_model_runtime_skips_the_suite_with_the_runners_labelled_reason(tmp_path):
    down = StartupError(ChatModelUnavailableError("Ollama is not running. Fix: `ollama serve`"))

    result = await run_conversation(
        [FAKE_FRIENDLY], offline(tmp_path), open_runner=opener_failing_with(down)
    )

    assert result.status == "skipped"
    assert result.skip_reason == (
        "local model runtime unavailable — Ollama is not running. Fix: `ollama serve`"
    )


AT = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def record(turns, events=(), errors=(), close_reason="confirmed"):
    return ConversationRecord(
        conversation_id="c",
        channel="text",
        started_at=AT,
        close_reason=close_reason,
        turns=[
            Turn(index=i, role=role, text=text, at=AT, latency_ms=ms)
            for i, (role, text, ms) in enumerate(turns)
        ],
        field_events=[
            FieldEvent(turn=1, field="order_number", proposed=v, accepted=ok) for v, ok in events
        ],
        errors=[ErrorEntry(at=AT, stage="llm", kind=kind, message="m") for kind in errors],
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )


def test_record_rates_count_reasks_tool_call_errors_and_forbidden_lookup_offers():
    offered = record(
        [
            ("customer", "NG-12", None),
            ("agent", "That needs 6 digits. I could also look up your order by email.", 2000),
            ("customer", "NG-123456", None),
            ("agent", "Thanks. What went wrong?", 3000),
        ],
        events=[("NG-12", False), ("NG-123456", True)],
        errors=["malformed_tool_call", "submit_refused"],
    )
    clean = record(
        [("customer", "NG-123456", None), ("agent", "Thanks!", 1000), ("customer", "x", None)]
    )

    metrics = {m.key: m for m in conversation_metrics([offered, clean])}

    assert metrics["mean_reasks"].value == 0.5  # one refused value over two conversations
    assert (metrics["tool_call_error_rate"].value, metrics["tool_call_error_rate"].detail) == (
        0.25,
        "1/4 customer turns",
    )
    assert (metrics["lookup_offer_rate"].value, metrics["lookup_offer_rate"].detail) == (0.5, "1/2")
    assert metrics["mean_reply_ms"].value == 2000
    assert metrics["guard_rate"].detail == "0/2"  # no reply had to be replaced


def test_conversations_where_a_reply_guard_replaced_the_model_reply_are_counted():
    guarded = record([("customer", "yes", None)], errors=["imitated_read_back"])
    plain = record([("customer", "yes", None)], errors=["submit_refused"])

    metrics = {m.key: m for m in conversation_metrics([guarded, plain])}

    assert metrics["guard_rate"].detail == "1/2"


async def test_incomplete_closes_report_how_often_the_model_chose_cannot_provide(tmp_path):
    never_gives_it = Scenario(
        name="no_order",
        about="The Fake proposes each answer as the order number; code refuses all three.",
        customer=["no idea", "I don't know it", "can't find it"],
        expected=Expected.model_validate(
            {"status": "incomplete", "close_reasons": ["cannot_provide", "reask_cap"]}
        ),
    )

    result = await run_conversation([never_gives_it, FAKE_FRIENDLY], offline(tmp_path))

    chosen = result.metric("cannot_provide_rate")
    assert (chosen.value, chosen.detail) == (0.0, "0/1 incomplete closes")
    assert result.metric("mean_reasks").value == 1.5  # 3 refusals over 2 conversations
