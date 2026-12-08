"""The model is asked once for the urgency when the customer answered it in their own words and
the model saved none (TASK-063).

TASK-056 trusts the model's level for such an answer, but only a level the model proposes. On
held-out conversations, and in the local build, the model often re-saved the other fields and
asked the urgency question again ("la necesito para el sábado que me voy de acampada" →
"¿Qué tan urgente es…?"), so the customer was asked until the re-ask limit."""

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
    "summary": "Broken headlamp.",
    "key_points": ["Broken headlamp."],
    "customer_goal": "Replace it.",
    "next_action": "Review the ticket.",
}
FIRST = "Hola, mi pedido NG-772111 llegó con la linterna rota."
FIELDS = {
    "order_number": "NG-772111",
    "description": "mi pedido NG-772111 llegó con la linterna rota",
    "category": "damaged_item",
}
ASK = "¿Qué tan urgente es: baja, media, alta o crítica?"
ANSWER = "la necesito para el sábado que me voy de acampada"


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


async def test_an_own_words_answer_the_model_left_unsaved_is_asked_for_once():
    model = FakeChatModel(
        [
            update(**FIELDS),
            ModelResponse(text=ASK),
            update(**FIELDS),  # the answer turn: the urgency left out
            ModelResponse(text=ASK),
            update(urgency="high"),  # after code's note
        ]
    )
    channel = ScriptedChannel([FIRST, ANSWER])

    record = await runner(model).run(channel)

    assert record.draft.urgency == "high"
    assert "alta" in channel.sent[2]  # code's read-back, not the question again
    assert any("urgency" in str(m.content) for m in model.requests[4] if m.content)


async def test_no_retry_when_the_message_is_no_answer():
    model = FakeChatModel(
        [update(**FIELDS), ModelResponse(text=ASK), update(**FIELDS), ModelResponse(text=ASK)]
    )
    channel = ScriptedChannel([FIRST, "no sé, tú decides"])

    record = await runner(model).run(channel)

    assert record.draft.urgency is None
    assert len(model.requests) == 4  # no extra call


async def test_prose_again_after_the_retry_keeps_the_first_reply():
    model = FakeChatModel(
        [
            update(**FIELDS),
            ModelResponse(text=ASK),
            update(**FIELDS),
            ModelResponse(text=ASK),
            ModelResponse(text="Entendido."),
        ]
    )
    channel = ScriptedChannel([FIRST, ANSWER])

    record = await runner(model).run(channel)

    assert record.draft.urgency is None
    assert channel.sent[2] == ASK


async def test_no_retry_on_a_description_that_leaves_category_and_urgency_missing():
    model = FakeChatModel(
        [
            update(order_number="NG-772111"),
            ModelResponse(text="¿Qué pasó?"),
            update(description="la linterna llegó rota"),
            ModelResponse(text="¿Qué tipo de problema es?"),
        ]
    )
    channel = ScriptedChannel(["Mi pedido es NG-772111", "la linterna llegó rota"])

    await runner(model).run(channel)

    assert len(model.requests) == 4
