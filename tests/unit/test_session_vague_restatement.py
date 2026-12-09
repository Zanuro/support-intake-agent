"""A vaguer restatement of a field the ticket already holds doesn't block the read-back (TASK-069).

In the fresh local build (es_knowledge_question) the model held a valid description, then on the
turn that gave the category and urgency it re-sent the description as "artículo equivocado". The
domain refused it as not specific, and any refusal kept the conversation collecting: no read-back,
and the model's prose asked for a description the ticket already had. A refusal for being empty or
not specific can't be the customer correcting a value, so it doesn't count when the field is held.
"""

import json
from datetime import UTC, datetime

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.fields import FieldName
from intake_agent.domain.intake_state import IntakeState, Phase
from intake_agent.domain.ticket import ProposedValues
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {
    "summary": "Wrong backpack.",
    "key_points": ["Wrong backpack."],
    "customer_goal": "Get the right one.",
    "next_action": "Review the ticket.",
}
FIRST = "Vale. Mi pedido NG-604218 llegó con la mochila equivocada."
SECOND = "artículo equivocado, urgencia baja"
DESCRIPTION = "Mi pedido llegó con la mochila equivocada"
ASK_AGAIN = "Lo siento, necesito más detalles sobre el problema. ¿Podría describirlo?"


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


async def test_a_vaguer_description_after_a_valid_one_still_gets_the_read_back():
    model = FakeChatModel(
        [
            update(order_number="NG-604218", description=DESCRIPTION),
            ModelResponse(text="¿Qué tipo de problema es?"),
            update(description="artículo equivocado", category="wrong_item", urgency="low"),
            ModelResponse(text=ASK_AGAIN),
        ]
    )
    channel = ScriptedChannel([FIRST, SECOND])

    record = await runner(model).run(channel)

    assert record.draft.description == DESCRIPTION
    assert record.draft.urgency == "low"
    read_back = channel.sent[2]
    assert "NG-604218" in read_back  # code's read-back of the whole ticket
    assert "necesito más detalles" not in read_back


def held_state() -> IntakeState:
    state = IntakeState().begin_turn("My order NG-482913: the stove leaks gas at the valve.")
    state, _ = state.update(
        ProposedValues(
            order_number="NG-482913",
            description="The stove leaks gas at the valve",
            category="damaged_item",
        )
    )
    return state.end_turn(call_cap_hit=False).begin_turn("damaged, high urgency")


def test_a_vague_refusal_of_a_held_field_does_not_keep_collecting():
    state, results = held_state().update(ProposedValues(description="damaged", urgency="high"))

    assert [r.accepted for r in results] == [False, True]
    assert state.phase is Phase.CONFIRMING
    assert state.end_turn(call_cap_hit=False).phase is Phase.CONFIRMING


def test_a_refused_correction_of_a_held_field_still_keeps_collecting():
    state, _ = held_state().update(ProposedValues(order_number="12345", urgency="high"))

    assert state.draft.order_number == "NG-482913"
    assert state.phase is Phase.COLLECTING  # the customer disputed a value: explain, re-ask


def test_a_vague_value_for_a_missing_field_is_still_a_reask():
    state = IntakeState().begin_turn("hi, my order NG-482913")
    state, _ = state.update(ProposedValues(order_number="NG-482913"))
    state = state.end_turn(call_cap_hit=False).begin_turn("it's broken")
    state, _ = state.update(ProposedValues(description="broken"))

    assert FieldName.DESCRIPTION in state.missing
    assert state.end_turn(call_cap_hit=False).reasks.get(FieldName.DESCRIPTION, 0) == 1
