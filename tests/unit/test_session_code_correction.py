"""An explicit urgency correction the model only acknowledges is saved by code (TASK-025).

Seen on qwen3:8b in the voice scenario `correction_after_read_back`: "Actually, the urgency is high,
not medium" got "Got it" and no `update_ticket`, so code read back the old value and the ticket was
submitted with it. Code now saves an explicitly stated urgency the model left unsaved, through the
same validated update, and the fresh read-back lets the customer confirm it."""

import json
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.record import ErrorStage, Speaker
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {
    "summary": "The customer reported a broken zipper.",
    "key_points": ["Sleeping bag zipper broke."],
    "customer_goal": "Get it fixed.",
    "next_action": "Review the ticket.",
}
ALL_FIELDS = {
    "order_number": "NG-264810",
    "description": "The zipper of my sleeping bag broke on the first night",
    "category": "damaged_item",
    "urgency": "medium",
}
FIRST = "Order NG-264810. The zipper of my sleeping bag broke on the first night, medium urgency."


def runner(model):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 6, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 2), timeout_s=5.0),
    )


def agent_lines(record):
    return [turn.text for turn in record.turns if turn.role is Speaker.AGENT]


async def test_a_correction_the_model_only_acknowledges_is_saved_and_read_back():
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=ALL_FIELDS)]),
            ModelResponse(text="Thanks."),
            ModelResponse(text="Got it, I've noted the urgency as high."),  # no tool call
        ]
    )

    record = await runner(model).run(
        ScriptedChannel([FIRST, "Actually, the urgency is high, not medium.", "yes"])
    )

    assert record.ticket is not None and record.ticket.urgency == "high"
    assert "with high urgency" in agent_lines(record)[2]  # code's fresh read-back
    saved = [e for e in record.field_events if e.field == "urgency" and e.accepted]
    assert saved[-1].proposed == "high"
    noted = [e for e in record.errors if e.kind == "correction_saved_by_code"]
    assert len(noted) == 1 and noted[0].stage is ErrorStage.LLM


async def test_a_correction_the_model_saved_itself_is_left_alone():
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=ALL_FIELDS)]),
            ModelResponse(text="Thanks."),
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"urgency": "high"})]
            ),
            ModelResponse(text="Updated."),
        ]
    )

    record = await runner(model).run(
        ScriptedChannel([FIRST, "Actually, the urgency is high, not medium.", "yes"])
    )

    assert record.ticket is not None and record.ticket.urgency == "high"
    assert not [e for e in record.errors if e.kind == "correction_saved_by_code"]


async def test_a_vague_message_is_left_to_the_model():
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=ALL_FIELDS)]),
            ModelResponse(text="Thanks."),
            ModelResponse(text="Is that all correct?"),
        ]
    )

    record = await runner(model).run(ScriptedChannel([FIRST, "hmm, maybe it's high", "yes"]))

    assert record.ticket is not None and record.ticket.urgency == "medium"


# --- The same backstop for an explicit category correction (TASK-031) ---------------------


async def test_a_category_correction_the_model_only_acknowledges_is_saved_and_read_back():
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=ALL_FIELDS)]),
            ModelResponse(text="Thanks."),
            ModelResponse(text="Got it, a wrong item."),  # no tool call
        ]
    )
    said = "The category is a wrong item, not a damaged item."

    record = await runner(model).run(ScriptedChannel([FIRST, said, "yes"]))

    assert record.ticket is not None and record.ticket.category == "wrong_item"
    assert "as a wrong item" in agent_lines(record)[2]  # code's fresh read-back
    saved = [e for e in record.field_events if e.field == "category" and e.accepted]
    assert saved[-1].proposed == "wrong_item"
    noted = [e for e in record.errors if e.kind == "correction_saved_by_code"]
    assert len(noted) == 1 and "category" in noted[0].message


async def test_a_category_correction_the_model_saved_itself_is_left_alone():
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=ALL_FIELDS)]),
            ModelResponse(text="Thanks."),
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"category": "wrong item"})]
            ),
        ]
    )
    said = "The category is a wrong item, not a damaged item."

    record = await runner(model).run(ScriptedChannel([FIRST, said, "yes"]))

    assert record.ticket is not None and record.ticket.category == "wrong_item"
    assert not [e for e in record.errors if e.kind == "correction_saved_by_code"]


async def test_a_category_named_while_still_collecting_is_saved_when_the_model_asks_again():
    # TASK-031 left this to the model before the read-back; TASK-050 measured the model asking
    # the same question again after a clear answer, so code now saves it (read back later).
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(
                        name="update_ticket",
                        arguments={"order_number": "NG-264810"},
                    )
                ]
            ),
            ModelResponse(text="What went wrong?"),
            ModelResponse(text="Which item was it?"),
        ]
    )

    record = await runner(model).run(
        ScriptedChannel(["NG-264810", "the category is a wrong item", "bye"])
    )

    assert record.draft.category == "wrong_item"
    assert [e for e in record.errors if e.kind == "correction_saved_by_code"]


WITHOUT_URGENCY = {k: v for k, v in ALL_FIELDS.items() if k != "urgency"}
FIRST_NO_URGENCY = "Order NG-264810. The zipper of my sleeping bag broke on the first night."


@pytest.mark.parametrize(
    ("answer", "level"),
    [
        ("pode esperar", "low"),
        ("ahora mismo", "critical"),
        ("critico", "critical"),
        ("bajo", "low"),
    ],
)
async def test_a_short_urgency_answer_the_model_only_asks_about_again_is_saved_by_code(
    answer, level
):
    """TASK-050, measured on qwen3:8b: answered "pode esperar" / "ahora mismo", the model asked
    the urgency question again without proposing a value, twice, and the ticket closed without
    one. Code saves a short answer that names exactly one level, then reads the ticket back."""
    asked = "How urgent is it: low, medium, high or critical?"
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=WITHOUT_URGENCY)]),
            ModelResponse(text=asked),
            ModelResponse(text=asked),  # prose only, no update_ticket
            ModelResponse(text=asked),  # after the nudge, still prose
        ]
    )

    record = await runner(model).run(ScriptedChannel([FIRST_NO_URGENCY, answer, "yes"]))

    assert record.ticket is not None and record.ticket.urgency == level
    assert any(e.kind == "correction_saved_by_code" for e in record.errors)


async def test_a_longer_message_naming_a_level_in_passing_is_left_to_the_model():
    model = FakeChatModel(
        [
            ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=WITHOUT_URGENCY)]),
            ModelResponse(text="How urgent is it?"),
            ModelResponse(text="Sorry, which urgency?"),
            ModelResponse(text="Sorry, which urgency?"),
        ]
    )

    record = await runner(model).run(
        ScriptedChannel(
            [FIRST_NO_URGENCY, "my friend said it was not that critical but I am not sure"]
        )
    )

    assert record.draft.urgency is None


async def test_a_category_named_in_the_customers_answer_the_model_ignores_is_saved_by_code():
    """TASK-050, measured: "Todavía no ha llegado y lo pedí hace dos semanas" got the category
    question again, four times, and the ticket closed without a category."""
    asked = "¿Qué tipo de problema es? ¿Y cuán urgente es?"
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-343322"})]
            ),
            ModelResponse(text="¿Qué pasó con su pedido?"),
            ModelResponse(
                tool_calls=[
                    ToolCall(
                        name="update_ticket",
                        arguments={
                            "description": "Todavía no ha llegado y lo pedí hace dos semanas."
                        },
                    )
                ]
            ),
            ModelResponse(text=asked),
            ModelResponse(text=asked),
            ModelResponse(text=asked),
        ]
    )

    record = await runner(model).run(
        ScriptedChannel(
            [
                "Mi pedido es NG-343322.",
                "Todavía no ha llegado y lo pedí hace dos semanas.",
                "media",
                "sí",
            ]
        )
    )

    assert record.ticket is not None
    assert (record.ticket.category, record.ticket.urgency) == ("shipping_delay", "medium")


@pytest.mark.parametrize(
    "said",
    [
        "La mochila llegó rota. Perdón, el pedido correcto es NG-343323.",
        "Sorry, I gave you the wrong number, it's NG-343323.",
        "Na verdade o pedido certo é NG-343323.",
    ],
)
async def test_an_order_number_correction_in_passing_replaces_the_saved_one(said):
    """TASK-050, measured: the model kept NG-343322 and the ticket went in with the wrong order."""
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-343322"})]
            ),
            ModelResponse(text="What happened?"),
            ModelResponse(text="How urgent is it?"),
            ModelResponse(text="How urgent is it?"),
        ]
    )

    record = await runner(model).run(ScriptedChannel(["NG-343322", said]))

    assert record.draft.order_number == "NG-343323"


async def test_a_second_order_number_without_a_correction_word_does_not_replace_the_first():
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-343322"})]
            ),
            ModelResponse(text="What happened?"),
            ModelResponse(text="Which order is this about?"),
            ModelResponse(text="Which order is this about?"),
        ]
    )

    record = await runner(model).run(
        ScriptedChannel(["NG-343322", "My other order NG-343323 arrived fine."])
    )

    assert record.draft.order_number == "NG-343322"


async def test_an_order_number_inside_a_question_is_saved_when_none_is_set():
    """TASK-050, measured: "¿Puedes buscar dónde está mi pedido NG-343322?" made the model search
    ("where is my order") and then ask for the order number three times."""
    model = FakeChatModel(
        [
            ModelResponse(text="No puedo ver el estado del pedido. ¿Me da su número de pedido?"),
            ModelResponse(text="¿Me puede decir su número de pedido?"),
        ]
    )

    record = await runner(model).run(
        ScriptedChannel(["¿Puedes buscar dónde está mi pedido NG-343322?"])
    )

    assert record.draft.order_number == "NG-343322"
