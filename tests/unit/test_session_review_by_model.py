"""TASK-054: the model recognises a request for a person, or frustration with this conversation,
in the customer's own words ("get me your manager", "¿hay alguien de carne y hueso?") and calls
offer_human_review; code makes the offer and needs the customer's yes. Measured on independently
written messages, the phrase lists alone caught 6 of 45."""

import json
from datetime import UTC, datetime

from intake_agent.agent import IntakeAgent
from intake_agent.agent.messages import Line, line
from intake_agent.agent.summariser import Summariser
from intake_agent.agent.tools import OFFER_HUMAN_REVIEW
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.record import Speaker
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

START = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
SUMMARY = json.dumps(
    {
        "summary": "The customer asked for a person.",
        "key_points": ["The customer asked for a person."],
        "customer_goal": "Talk to a person.",
        "next_action": "Review the record.",
    }
)


def calls(*pairs):
    return ModelResponse(tool_calls=[ToolCall(name=n, arguments=a) for n, a in pairs])


def offer(reason):
    return calls(("offer_human_review", {"reason": reason}))


async def run(responses, lines):
    model = FakeChatModel(responses)
    runner = SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(START),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[SUMMARY]), timeout_s=5),
    )
    record = await runner.run(ScriptedChannel(lines))
    return record, model


def agent_lines(record):
    return [t.text for t in record.turns if t.role is Speaker.AGENT]


def test_the_tool_offers_two_reasons_and_the_prompt_says_when_to_call_it():
    from intake_agent.agent.prompts import SYSTEM_PROMPT

    schema = json.loads(json.dumps(OFFER_HUMAN_REVIEW.parameters))
    reasons = schema["properties"]["reason"]["enum"]
    assert reasons == ["asked_for_a_person", "frustrated_with_this_chat"]
    assert "offer_human_review" in SYSTEM_PROMPT


async def test_a_request_for_a_person_in_the_customers_words_gets_the_offer():
    record, _ = await run([offer("asked_for_a_person")], ["get me your manager"])

    assert agent_lines(record)[1] == line(Line.REVIEW_OFFER_REQUESTED, "en")
    assert record.ticket is None
    assert any(e.kind == "review_offer_by_model" for e in record.errors)


async def test_frustration_with_the_chat_gets_the_frustration_offer_in_the_customers_language():
    record, _ = await run(
        [offer("frustrated_with_this_chat")], ["esto no sirve para nada, eres un bot inútil"]
    )

    assert agent_lines(record)[1] == line(Line.REVIEW_OFFER, "es")


async def test_values_given_in_the_same_message_are_kept_before_the_offer():
    record, _ = await run(
        [
            calls(
                ("update_ticket", {"order_number": "NG-310442"}),
                ("offer_human_review", {"reason": "frustrated_with_this_chat"}),
            )
        ],
        ["NG-310442. NEVER. ARRIVED. how many times do i have to type this"],
    )

    assert record.draft.order_number == "NG-310442"
    assert agent_lines(record)[1] == line(Line.REVIEW_OFFER, "en")


async def test_after_the_customer_declined_the_model_cannot_offer_again():
    record, model = await run(
        [
            offer("asked_for_a_person"),
            offer("asked_for_a_person"),
            ModelResponse(text="Understood. What's your order number?"),
        ],
        ["can a human take over", "no thanks", "ugh, this again"],
    )

    assert agent_lines(record)[1] == line(Line.REVIEW_OFFER_REQUESTED, "en")
    assert agent_lines(record)[-2] == "Understood. What's your order number?"  # then input ends
    declined = json.loads([m for m in model.requests[-1] if m.role == "tool"][-1].content)
    assert declined["offered"] is False


async def test_an_unknown_reason_is_a_malformed_call_and_no_offer():
    record, _ = await run(
        [offer("angry"), ModelResponse(text="What's your order number?")], ["hello"]
    )

    assert agent_lines(record)[1] == "What's your order number?"
    assert any(e.kind == "malformed_tool_call" for e in record.errors)
