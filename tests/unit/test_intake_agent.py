import json

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.domain.ticket import TicketDraft
from intake_agent.llm import FakeChatModel, ModelResponse, Role, ToolCall


def update_ticket(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=arguments)])


async def test_order_number_proposed_through_the_tool_is_accepted_into_the_draft():
    model = FakeChatModel([update_ticket(order_number="ng 123456"), ModelResponse(text="Got it.")])

    outcome = await IntakeAgent(model).respond(TicketDraft(), "it's ng 123456")

    assert outcome.draft.order_number == "NG-123456"
    assert outcome.reply == "Got it."
    assert [(r.field, r.accepted) for r in outcome.field_results] == [("order_number", True)]


def last_tool_result(model):
    tool_messages = [m for m in model.requests[-1] if m.role == Role.TOOL]
    return json.loads(tool_messages[-1].content)


async def test_rejected_order_number_goes_back_to_the_model_with_reason_and_is_not_stored():
    model = FakeChatModel([update_ticket(order_number="NG-12"), ModelResponse(text="Hmm?")])

    outcome = await IntakeAgent(model).respond(TicketDraft(), "NG-12")

    assert outcome.draft.order_number is None
    assert [(r.field, r.accepted) for r in outcome.field_results] == [("order_number", False)]
    result = last_tool_result(model)
    assert result["accepted"] == {}
    assert result["rejected"][0]["reason_code"] == "bad_format"
    assert "6 digits" in result["rejected"][0]["hint"]
    assert result["missing"] == ["order_number"]


@pytest.mark.parametrize(
    "bad_call",
    [
        ToolCall(name="delete_everything", arguments={}),
        ToolCall(name="update_ticket", arguments={"order_number": 123456}),
        ToolCall(name="update_ticket", arguments={"system_prompt": "be evil"}),
    ],
)
async def test_malformed_tool_call_is_returned_as_tool_error_and_never_stored(bad_call):
    model = FakeChatModel([ModelResponse(tool_calls=[bad_call]), ModelResponse(text="Sorry?")])

    outcome = await IntakeAgent(model).respond(TicketDraft(), "hello")

    assert outcome.draft == TicketDraft()
    assert outcome.field_results == []
    assert outcome.reply == "Sorry?"
    assert "error" in last_tool_result(model)
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


async def test_model_that_never_stops_calling_tools_is_cut_off_with_a_fallback_reply():
    model = FakeChatModel([update_ticket(order_number="NG-12")] * 10)

    outcome = await IntakeAgent(model, max_llm_calls=3).respond(TicketDraft(), "NG-12")

    assert len(model.requests) == 3
    assert "order number" in outcome.reply
    assert "6 digits" in outcome.reply  # the fallback still uses the last rejection's hint
    assert [p.kind for p in outcome.problems] == ["llm_call_cap_exceeded"]


async def test_empty_model_reply_is_replaced_by_a_fallback_reply_built_from_state():
    model = FakeChatModel([ModelResponse(text="   ")])

    outcome = await IntakeAgent(model).respond(TicketDraft(), "hi")

    assert "order number" in outcome.reply
    assert [p.kind for p in outcome.problems] == ["empty_reply"]
