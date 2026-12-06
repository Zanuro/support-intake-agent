"""An explicit urgency correction the model only acknowledges is saved by code (TASK-025).

Seen on qwen3:8b in the voice scenario `correction_after_read_back`: "Actually, the urgency is high,
not medium" got "Got it" and no `update_ticket`, so code read back the old value and the ticket was
submitted with it. Code now saves an explicitly stated urgency the model left unsaved, through the
same validated update, and the fresh read-back lets the customer confirm it."""

import json
from datetime import UTC, datetime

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


async def test_a_category_named_while_still_collecting_is_left_to_the_model():
    # Only answers to the read-back get the backstop: before it, the model asks as usual.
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

    assert record.draft.category is None
    assert not [e for e in record.errors if e.kind == "correction_saved_by_code"]
