"""No question for a field code saved this turn (TASK-060).

When the model leaves an order number the customer gave unsaved, code saves it after the model's
turn (TASK-025). The reply was written before that, from a draft still missing it, so it could ask
for the number the customer had just given ("¿Me puede decir su número de pedido?", 13 of 528
qwen3:8b records). That question is now replaced by the question for the next missing field."""

import json
from datetime import UTC, datetime

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {
    "summary": "The customer reported a torn mattress cover.",
    "key_points": ["Torn cover."],
    "customer_goal": "Get it replaced.",
    "next_action": "Review the ticket.",
}
SAID = "el pedido NG-293714 me ha llegado con la funda del colchon hinchable rajada"


def runner(model):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 8, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 2), timeout_s=5.0),
    )


def update(**values):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=values)])


async def test_the_question_for_an_order_number_code_just_saved_asks_for_the_next_field():
    model = FakeChatModel(
        [
            update(description=SAID, category="damaged_item"),  # order number left out
            ModelResponse(text="¿Me puede decir su número de pedido?"),
        ]
    )
    channel = ScriptedChannel([SAID])

    record = await runner(model).run(channel)

    assert record.draft.order_number == "NG-293714"  # saved by code
    reply = channel.sent[1]
    assert "número de pedido" not in reply
    assert "urgencia" in reply.lower() or "urgente" in reply.lower()


async def test_a_question_for_a_field_still_missing_is_kept():
    model = FakeChatModel(
        [
            update(order_number="NG-293714", description=SAID, category="damaged_item"),
            ModelResponse(text="Entendido. ¿Qué tan urgente es?"),
        ]
    )
    channel = ScriptedChannel([SAID])

    await runner(model).run(channel)

    assert channel.sent[1] == "Entendido. ¿Qué tan urgente es?"
