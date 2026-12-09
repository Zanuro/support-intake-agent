"""Two edges of the confirmation step a review found (TASK-072).

1. A clear yes that also names another order ("Yes, correct. Please also check NG-111111.")
   crashed with SubmitRefusedError: code's backstop saw a confirming yes, but `submit` re-read
   the second order number as an unsaved change (the backstop rightly never saves an order
   number that isn't a correction). The web API answered 500.
2. "Ok, thanks, bye" in answer to the read-back closed the conversation as abandoned, throwing
   away a complete ticket, while "Perfect, thanks, bye" submitted it: "ok" and "vale" are
   goodbye filler too, and the goodbye check ran before the yes."""

import json
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {"summary": "s", "key_points": ["k"], "customer_goal": "g", "next_action": "n"}
FIELDS = {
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
        clock=FakeClock(datetime(2026, 12, 9, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 3), timeout_s=5.0),
    )


def model():
    update = ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=FIELDS)])
    return FakeChatModel([update] + [ModelResponse(text="Thanks!")] * 6)


async def test_a_yes_that_mentions_another_order_submits_the_ticket_read_back():
    channel = ScriptedChannel([FIRST, "Yes, correct. Please also check NG-111111."])

    record = await runner(model()).run(channel)

    assert record.status == "complete"
    assert record.ticket is not None and record.ticket.order_number == "NG-264810"


@pytest.mark.parametrize(
    "answer",
    ["Ok, thanks, bye", "Vale, gracias, adiós", "Ok obrigado tchau", "Perfect, thanks, bye"],
)
async def test_a_yes_with_a_goodbye_at_the_read_back_submits(answer):
    record = await runner(model()).run(ScriptedChannel([FIRST, answer]))

    assert record.status == "complete" and record.close_reason == "confirmed"


async def test_a_plain_goodbye_at_the_read_back_still_leaves_without_submitting():
    record = await runner(model()).run(ScriptedChannel([FIRST, "bye"]))

    assert record.status == "abandoned" and record.ticket is None


async def test_a_submit_code_refuses_after_a_yes_never_crashes_the_turn(monkeypatch):
    from intake_agent.domain.intake_state import IntakeState, Refusal, SubmitRefusedError

    def refuse(self):
        raise SubmitRefusedError(Refusal.CHANGED_SINCE_READ_BACK, "forced for the test")

    monkeypatch.setattr(IntakeState, "submit", refuse)
    channel = ScriptedChannel([FIRST, "Yes, that's all correct, thank you."])

    record = await runner(model()).run(channel)  # no exception

    assert record.status != "complete" and record.ticket is None
