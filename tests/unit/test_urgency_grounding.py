"""Urgency only from the customer's own words (TASK-031).

The extraction eval showed qwen3:8b storing an urgency nobody implied in 8 of 39 first messages
("I want my money back" → high). The scope still lets the agent infer urgency when it is obvious
("I need it for a trip tomorrow" → high), so code accepts a proposed urgency only when something
the customer said so far is an urgency or time-pressure cue; otherwise it is refused `not_stated`
and the agent asks the urgency question."""

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.messages import rejection_hint
from intake_agent.domain.fields import (
    URGENCY_NOT_STATED,
    FieldName,
    InvalidFieldValueError,
    ReasonCode,
    check_urgency_heard,
    mentions_urgency,
)
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.ticket import ProposedValues, TicketDraft, apply
from intake_agent.llm import FakeChatModel, ModelResponse, Role, ToolCall


@pytest.mark.parametrize(
    "said",
    [
        "It's urgent.",
        "Low urgency.",
        "medium priority please",
        "I need it asap",
        "It's fairly urgent.",
        "Not very urgent, whenever you can.",
        "This is an emergency, the gas stove is leaking!",
        "I need it for a trip tomorrow.",
        "We leave this weekend",
        "I need it today",
        "please fix it right away",
        "I can't wait much longer",
        "no rush at all",
        # Spanish and Portuguese
        "Es urgente.",
        "Lo necesito para mañana.",
        "Me voy de viaje el sábado",
        "lo necesito hoy",
        "Não é urgente.",
        "Preciso para amanhã",
        "vou viajar, é para uma viagem",
    ],
)
def test_an_urgency_or_time_pressure_cue_counts_as_said(said):
    assert mentions_urgency(said)


@pytest.mark.parametrize(
    "said",
    [
        "I want my money back for the stove, order NG-559204.",
        "I was charged twice for order NG-118274.",
        "You sent me the wrong size boots, I ordered 42 and got 44.",
        "I can't log in to my account since yesterday.",
        "I ordered 3 tents on May 12, order NG-904417, and one arrived with a cracked pole.",
        "The left strap of my daypack started fraying after one hike and now the buckle has "
        "fallen off.",
        "I don't have my order number, but my lantern doesn't turn on.",
        "Quero um reembolso do pedido NG-559204.",
        "Mi pedido NG-731942 no ha llegado.",
    ],
)
def test_a_message_without_any_cue_says_nothing_about_urgency(said):
    assert not mentions_urgency(said)


def test_an_urgency_nobody_implied_is_refused_with_its_own_reason_and_hint():
    with pytest.raises(InvalidFieldValueError) as refused:
        check_urgency_heard("high", "I want my money back for the stove.")

    assert refused.value.reason_code is ReasonCode.NOT_STATED
    assert refused.value.hint == URGENCY_NOT_STATED


def test_the_ticket_keeps_out_a_guessed_urgency_and_keeps_the_other_values():
    said = "I want my money back for the stove, order NG-559204."
    draft, results = apply(
        TicketDraft(),
        ProposedValues(order_number="NG-559204", category="money back", urgency="high"),
        heard=said,
    )

    assert (draft.order_number, draft.category, draft.urgency) == (
        "NG-559204",
        "return_refund",
        None,
    )
    refused = [(r.field, r.reason_code) for r in results if not r.accepted]
    assert refused == [("urgency", "not_stated")]


def test_an_urgency_inferred_from_a_deadline_is_accepted():
    said = "My headlamp arrived broken and I need it for a trip tomorrow."
    draft, _ = apply(TicketDraft(), ProposedValues(urgency="high"), heard=said)

    assert draft.urgency == "high"


def test_a_cue_in_an_earlier_message_still_counts():
    heard = "Order NG-123456, it's quite urgent.\nThe zipper broke."
    draft, _ = apply(TicketDraft(), ProposedValues(urgency="high"), heard=heard)

    assert draft.urgency == "high"


@pytest.mark.parametrize("language", ["es", "pt"])
def test_the_not_stated_hint_is_translated(language):
    hint = rejection_hint(FieldName.URGENCY, ReasonCode.NOT_STATED, URGENCY_NOT_STATED, language)

    assert hint != URGENCY_NOT_STATED
    assert ("urgente" in hint) or ("urgência" in hint) or ("urgencia" in hint)


async def test_the_agent_turn_tells_the_model_why_and_leaves_urgency_to_ask_for():
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(
                        name="update_ticket",
                        arguments={
                            "order_number": "NG-559204",
                            "description": "I want my money back for the stove",
                            "category": "return_refund",
                            "urgency": "high",
                        },
                    )
                ]
            ),
            ModelResponse(text="How urgent is it: low, medium, high or critical?"),
        ]
    )
    said = "I want my money back for the stove, order NG-559204."

    outcome = await IntakeAgent(model).respond(IntakeState().begin_turn(said))

    assert outcome.state.missing == ["urgency"]
    assert outcome.reply == "How urgent is it: low, medium, high or critical?"
    tool_result = next(m for m in model.requests[1] if m.role is Role.TOOL)
    assert "not_stated" in tool_result.content
