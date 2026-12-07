"""Summariser: end-of-conversation summary from the summary model, with a deterministic fallback."""

import asyncio
import json
from datetime import UTC, datetime

import pytest

from intake_agent.agent.prompts import SUMMARY_PROMPT
from intake_agent.agent.summariser import Summariser, fallback_summary
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.record import ChannelKind, ConversationRecord, Metadata, Speaker, Turn
from intake_agent.domain.ticket import Ticket, TicketDraft
from intake_agent.llm import (
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    FakeChatModel,
    RateLimitedError,
)

AT = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
DRAFT = TicketDraft(
    order_number="NG-123456",
    description="The tent pole snapped on first use",
    category="damaged_item",
    urgency="high",
)
TRANSCRIPT = [
    (Speaker.AGENT, "Hi, what's your order number?"),
    (Speaker.CUSTOMER, "NG-123456, the tent pole snapped on first use, asap"),
    (Speaker.AGENT, "Let me read your ticket back... Is that all correct?"),
    (Speaker.CUSTOMER, "yes"),
]
MODEL_SUMMARY = {
    "summary": "The customer's tent pole snapped on first use; a high-urgency ticket was filed.",
    "key_points": ["Order NG-123456", "Tent pole snapped on first use", "High urgency"],
    "customer_goal": "Get the broken tent pole fixed or replaced.",
    "next_action": "Support team follows up on ticket TKT-1.",
}


def closed_record(
    *,
    status=ConversationStatus.COMPLETE,
    close_reason=CloseReason.CONFIRMED,
    draft=DRAFT,
    ticket_id="TKT-1",
    transcript=TRANSCRIPT,
):
    record = ConversationRecord(
        conversation_id="c-1",
        channel=ChannelKind.TEXT,
        started_at=AT,
        status=status,
        close_reason=close_reason,
        draft=draft,
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )
    if ticket_id is not None:
        record.ticket = Ticket(ticket_id=ticket_id, **draft.model_dump())
    record.turns = [
        Turn(index=i, role=role, text=text, at=AT) for i, (role, text) in enumerate(transcript)
    ]
    return record


async def test_valid_model_json_becomes_the_stored_summary_generated_by_llm():
    model = FakeChatModel(summaries=[json.dumps(MODEL_SUMMARY)])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.model_dump() == {**MODEL_SUMMARY, "generated_by": "llm"}
    assert outcome.problem is None


async def test_unavailable_summary_model_gives_a_fallback_summary_and_a_problem():
    model = FakeChatModel(summaries=[ChatModelUnavailableError("Ollama is not reachable")])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None
    assert outcome.problem.kind == "summary_unavailable"
    assert "Ollama is not reachable" in outcome.problem.message


async def test_rate_limited_summary_model_gives_a_fallback_summary_naming_the_kind():
    model = FakeChatModel(summaries=[RateLimitedError("Rate limit reached (TPM)", 30.0)])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None
    assert outcome.problem.kind == "summary_unavailable"
    assert outcome.problem.message.startswith("rate_limited:")


class SilentModel:
    """A summary model that never answers (e.g. still loading, or stuck)."""

    model_id = "silent"

    async def complete_json(self, messages, schema):
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_summary_model_that_does_not_answer_in_time_gives_the_fallback():
    summariser = Summariser(SilentModel(), timeout_s=0.01)

    outcome = await asyncio.wait_for(summariser.summarise(closed_record()), timeout=5)

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_timeout"


async def test_request_timeout_reported_by_the_model_adapter_is_a_summary_timeout():
    model = FakeChatModel(summaries=[ChatModelTimeoutError("no answer from Ollama in time")])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_timeout"


async def test_answer_that_is_not_json_gives_the_fallback():
    model = FakeChatModel(summaries=['{"summary": "The customer'])  # cut off mid-answer

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_invalid_json"


@pytest.mark.parametrize(
    "answer",
    [
        {k: v for k, v in MODEL_SUMMARY.items() if k != "key_points"},
        {**MODEL_SUMMARY, "refund_promised": True},
        {**MODEL_SUMMARY, "key_points": "Order NG-123456"},
        ["not", "an", "object"],
    ],
    ids=["missing-key-points", "extra-key", "key-points-not-a-list", "not-an-object"],
)
async def test_json_that_does_not_match_the_summary_schema_gives_the_fallback(answer):
    model = FakeChatModel(summaries=[json.dumps(answer)])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_invalid"


@pytest.mark.parametrize(
    "answer",
    [
        {**MODEL_SUMMARY, "summary": "   "},
        {**MODEL_SUMMARY, "key_points": []},
        {**MODEL_SUMMARY, "key_points": [""]},
        {**MODEL_SUMMARY, "key_points": [f"point {n}" for n in range(20)]},
        {**MODEL_SUMMARY, "next_action": "x" * 5000},
    ],
    ids=["blank-summary", "no-key-points", "blank-key-point", "too-many-points", "runaway"],
)
async def test_empty_or_runaway_summary_content_gives_the_fallback(answer):
    model = FakeChatModel(summaries=[json.dumps(answer)])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.problem is not None and outcome.problem.kind == "summary_invalid"


async def test_model_gets_the_summary_prompt_then_the_conversation_as_user_data_and_the_schema():
    model = FakeChatModel(summaries=[json.dumps(MODEL_SUMMARY)])

    await Summariser(model, timeout_s=5).summarise(closed_record())

    [(messages, schema)] = model.json_requests
    assert [m.role for m in messages] == ["system", "user"]  # customer text stays in the user role
    assert messages[0].content == SUMMARY_PROMPT
    conversation = messages[1].content
    assert "Customer: NG-123456, the tent pole snapped on first use, asap" in conversation
    assert "Agent: Hi, what's your order number?" in conversation
    assert "TKT-1" in conversation and "complete" in conversation
    assert "Kind of problem: damaged item" in conversation and "damaged_item" not in conversation
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == {"summary", "key_points", "customer_goal", "next_action"}
    assert schema["additionalProperties"] is False


async def test_conversation_where_the_customer_never_spoke_is_summarised_without_the_model():
    model = FakeChatModel(summaries=[json.dumps(MODEL_SUMMARY)])
    record = closed_record(
        status=ConversationStatus.ABANDONED,
        close_reason=CloseReason.INPUT_ENDED,
        draft=TicketDraft(),
        ticket_id=None,
        transcript=[(Speaker.AGENT, "Hi, what's your order number?")],
    )

    outcome = await Summariser(model, timeout_s=5).summarise(record)

    assert model.json_requests == []  # nothing to summarise: the model could only invent
    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_empty_transcript"


@pytest.mark.parametrize(
    "answer",
    [
        {**MODEL_SUMMARY, "key_points": ["Order NG-999999", "Tent pole snapped"]},
        {**MODEL_SUMMARY, "next_action": "Follow up on ticket TKT-7K4Q2M."},
    ],
    ids=["invented-order-number", "invented-ticket-id"],
)
async def test_summary_naming_an_order_or_ticket_that_is_not_in_the_conversation_falls_back(answer):
    model = FakeChatModel(summaries=[json.dumps(answer)])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_ungrounded"
    assert "NG-999999" not in outcome.summary.model_dump_json()


async def test_raw_enum_values_in_the_model_summary_are_stored_in_plain_words():
    answer = {
        **MODEL_SUMMARY,
        "summary": "A shipping_delay was reported.",
        "key_points": ["Kind of problem: damaged_item", "order_number NG-123456"],
        "customer_goal": "Reach me at john_doe@example.com about the damaged_item.",
    }
    model = FakeChatModel(summaries=[json.dumps(answer)])

    outcome = await Summariser(model, timeout_s=5).summarise(closed_record())

    assert outcome.summary.summary == "A shipping delay was reported. Urgency: high."
    assert outcome.summary.key_points == ["Kind of problem: damaged item", "order number NG-123456"]
    assert (
        outcome.summary.customer_goal == "Reach me at john_doe@example.com about the damaged item."
    )


def test_fallback_for_a_submitted_ticket_states_the_ticket_and_its_details_in_plain_words():
    summary = fallback_summary(closed_record())

    assert summary.generated_by == "fallback"
    assert "TKT-1" in summary.summary and "NG-123456" in summary.summary
    assert summary.key_points == [
        "Order number: NG-123456",
        'What happened: "The tent pole snapped on first use"',
        "Kind of problem: damaged item",
        "Urgency: high",
    ]
    assert summary.customer_goal == 'Get help with: "The tent pole snapped on first use"'
    assert "TKT-1" in summary.next_action
    assert not any("_" in text for text in texts(summary))  # no raw enum values


def texts(summary):
    return [summary.summary, *summary.key_points, summary.customer_goal, summary.next_action]


def test_fallback_for_an_incomplete_close_says_why_it_stopped_and_what_is_missing():
    draft = TicketDraft(order_number="NG-123456", contact_email="ana@example.com")
    record = closed_record(
        status=ConversationStatus.INCOMPLETE,
        close_reason=CloseReason.REASK_CAP,
        draft=draft,
        ticket_id=None,
    )
    record.missing_fields = ["description", "category", "urgency"]

    summary = fallback_summary(record)

    assert "not submitted" in summary.summary
    assert "repeated attempts" in summary.summary  # the close reason, in words
    assert summary.key_points == [
        "Order number: NG-123456",
        "Email address: ana@example.com",
        "Still missing: description, kind of problem, urgency",
    ]
    assert summary.customer_goal == "Not stated: the customer did not describe the problem."
    assert "ana@example.com" in summary.next_action
    assert "description, kind of problem, urgency" in summary.next_action


def test_fallback_for_a_customer_who_left_at_once_says_there_is_nobody_to_contact():
    record = closed_record(
        status=ConversationStatus.ABANDONED,
        close_reason=CloseReason.INPUT_ENDED,
        draft=TicketDraft(),
        ticket_id=None,
    )
    record.missing_fields = ["order_number", "description", "category", "urgency"]

    summary = fallback_summary(record)

    assert "closed the chat" in summary.summary
    assert summary.key_points == [
        "Still missing: order number, description, kind of problem, urgency"
    ]
    assert "no contact details" in summary.next_action.lower()
    assert "get in touch again" in summary.next_action


def test_fallback_for_a_customer_who_left_before_confirming_asks_to_confirm_the_details():
    record = closed_record(
        status=ConversationStatus.ABANDONED,
        close_reason=CloseReason.CUSTOMER_LEFT,
        ticket_id=None,
    )

    summary = fallback_summary(record)

    assert "not submitted" in summary.summary and "said goodbye" in summary.summary
    assert not any(point.startswith("Still missing") for point in summary.key_points)
    assert "confirm" in summary.next_action and "needed: )" not in summary.next_action


async def test_summary_model_is_told_the_customer_language_and_writes_in_english():
    model = FakeChatModel(summaries=[json.dumps(MODEL_SUMMARY)])
    record = closed_record()
    record.language = "es"

    await Summariser(model, timeout_s=5).summarise(record)

    [(messages, _)] = model.json_requests
    assert "Customer language: Spanish" in messages[-1].content
    assert "Write in English" in messages[0].content


async def test_non_english_summary_retried_then_falls_back():
    spanish = json.dumps(
        {**MODEL_SUMMARY, "summary": "El pedido llegó roto y el cliente necesita ayuda."}
    )
    outcome = await Summariser(FakeChatModel(summaries=[spanish, spanish]), timeout_s=5).summarise(
        closed_record()
    )
    assert outcome.summary.generated_by == "fallback"
    assert outcome.problem is not None and outcome.problem.kind == "summary_not_english"


async def test_summary_retains_customer_name_and_urgency_even_when_model_omits_them():
    draft = DRAFT.model_copy(update={"customer_name": "Ana Souza"})
    reply = {**MODEL_SUMMARY, "summary": "The tent broke.", "key_points": ["Pole snapped."]}
    outcome = await Summariser(FakeChatModel(summaries=[json.dumps(reply)]), 5).summarise(
        closed_record(draft=draft)
    )
    text = " ".join([outcome.summary.summary, *outcome.summary.key_points])
    assert "Ana Souza" in text and "high" in text and "Pole snapped." in text


async def test_summary_restores_the_actual_ticket_reference_if_the_model_omits_it():
    reply = {**MODEL_SUMMARY, "next_action": "Support will follow up."}
    outcome = await Summariser(FakeChatModel(summaries=[json.dumps(reply)]), 5).summarise(
        closed_record()
    )
    assert "TKT-1" in outcome.summary.summary


async def test_conflicting_model_urgency_is_replaced_by_the_confirmed_ticket_facts():
    reply = {**MODEL_SUMMARY, "summary": "A low-priority ticket was filed."}
    outcome = await Summariser(FakeChatModel(summaries=[json.dumps(reply)]), 5).summarise(
        closed_record()
    )
    text = " ".join([outcome.summary.summary, *outcome.summary.key_points]).lower()
    assert outcome.problem is not None and outcome.problem.kind == "summary_conflicting_urgency"
    assert "low-priority" not in text and "high" in text
