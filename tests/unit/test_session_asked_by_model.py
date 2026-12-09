"""The field asked for is the one the agent's last reply asked, not only the first missing one
(TASK-071).

Live acceptance after TASK-070 (es_own_words_urgency, first attempt): the hosted model saved the
order number and category but no description, then asked for the urgency. Code took the
description as the question being answered, so "la necesito para el sábado que me voy de
acampada" did not count as an urgency answer and the model's level was refused as not stated."""

import json
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.fields import FieldName
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.ticket import ProposedValues
from intake_agent.domain.utterances import asks_only_urgency
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {
    "summary": "Broken lantern.",
    "key_points": ["Broken lantern."],
    "customer_goal": "Replace it.",
    "next_action": "Review the ticket.",
}
FIRST = "Hola, mi pedido NG-763639 llegó con la linterna rota."
ASK_URGENCY = (
    "Gracias. ¿Me puede decir con qué urgencia lo necesita resolver (baja, media, alta o crítica)?"
)
ANSWER = "la necesito para el sábado que me voy de acampada"


@pytest.mark.parametrize(
    "reply",
    [
        ASK_URGENCY,
        "How urgent is this for you?",
        "Thanks. What urgency should I put down: low, medium, high or critical?",
        "¿Qué tan urgente es?",
        "Entendido. Qual é a urgência do seu caso?",
    ],
)
def test_a_reply_whose_question_is_only_the_urgency(reply):
    assert asks_only_urgency(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Could you tell me what happened and how urgent it is?",
        "¿Me puede decir qué problema tuvo con su pedido y cuán urgente es?",
        "Can you describe the problem? Also, how urgent is it?",
        "What's your order number, and how urgent is this?",
        "I've noted the urgency as high.",  # no question
        "What happened with your order?",
        "",
    ],
)
def test_a_reply_that_asks_something_else_or_nothing(reply):
    assert not asks_only_urgency(reply)


def test_the_asked_field_follows_the_agent_s_urgency_question():
    state = IntakeState().begin_turn(FIRST)
    state, _ = state.update(ProposedValues(order_number="NG-763639", category="damaged_item"))
    state = state.end_turn(call_cap_hit=False)

    assert state.begin_turn(ANSWER).asked is FieldName.DESCRIPTION  # no reply known: first missing
    assert state.begin_turn(ANSWER, last_reply=ASK_URGENCY).asked is FieldName.URGENCY
    assert state.begin_turn(ANSWER, last_reply=ASK_URGENCY).urgency_in_own_words


def test_an_urgency_question_when_the_urgency_is_saved_changes_nothing():
    state = IntakeState().begin_turn("NG-763639, broken lantern, high urgency")
    state, _ = state.update(ProposedValues(order_number="NG-763639", urgency="high"))
    state = state.end_turn(call_cap_hit=False)

    assert state.begin_turn(ANSWER, last_reply=ASK_URGENCY).asked is FieldName.DESCRIPTION


def runner(model):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 9, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 2), timeout_s=5.0),
    )


def update(**values):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=values)])


async def test_an_own_words_answer_to_the_model_s_urgency_question_is_saved():
    model = FakeChatModel(
        [
            update(order_number="NG-763639", category="damaged_item"),
            ModelResponse(text=ASK_URGENCY),
            update(urgency="high"),
            ModelResponse(text="¿Me puede contar qué pasó con la linterna?"),
        ]
    )
    channel = ScriptedChannel([FIRST, ANSWER])

    record = await runner(model).run(channel)

    assert record.draft.urgency == "high"
    assert not [e for e in record.field_events if e.field == "urgency" and not e.accepted]
