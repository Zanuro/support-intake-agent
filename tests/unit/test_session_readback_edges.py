"""Edge cases at the read-back and while collecting, from local edge-case runs (TASK-074).

- An urgency corrected in the customer's own words at the read-back ("it's not super urgent, the
  trip is next month") was refused as never stated; the model said it had changed it, the
  customer said yes, and the submit was refused: the ticket still said high.
- "Never mind, I figured it out, it works now" counted as an own-words urgency answer, so the
  model was asked for a level and guessed one.
- A plain "no" to the read-back got the whole read-back again instead of "what should I change?"
- "What do you need from me?" got the line for shop questions nobody can answer."""

import json
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.ticket import ProposedValues
from intake_agent.domain.utterances import asks_about_intake, gives_an_answer
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {"summary": "s", "key_points": ["k"], "customer_goal": "g", "next_action": "n"}
FIRST = "Order NG-397842: one sleeping bag has a big tear along the seam. Damaged, it's urgent."
FIELDS = {
    "order_number": "NG-397842",
    "description": "one sleeping bag has a big tear along the seam",
    "category": "damaged_item",
    "urgency": "high",
}
NOT_URGENT = "it's not super urgent, the trip is next month"


def runner(model):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 9, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 3), timeout_s=5.0),
    )


def update(**values):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=values)])


def read_back_state() -> IntakeState:
    state = IntakeState().begin_turn(FIRST)
    state, _ = state.update(ProposedValues(**FIELDS))
    return state.end_turn(call_cap_hit=False).read_back_given()


def test_an_own_words_urgency_correction_at_the_read_back_is_trusted():
    state, results = (
        read_back_state().begin_turn(NOT_URGENT).update(ProposedValues(urgency="medium"))
    )

    assert [r.accepted for r in results] == [True]
    assert state.draft.urgency == "medium"


def test_an_urgency_never_mentioned_at_the_read_back_is_still_refused():
    _, results = (
        read_back_state()
        .begin_turn("the description is fine")
        .update(ProposedValues(urgency="low"))
    )

    assert [r.accepted for r in results] == [False]


async def test_the_corrected_urgency_is_read_back_and_submitted():
    model = FakeChatModel(
        [update(**FIELDS), update(urgency="medium"), ModelResponse(text="Updated.")]
        + [ModelResponse(text="Thanks!")] * 3
    )
    channel = ScriptedChannel([FIRST, NOT_URGENT, "yes that's right"])

    record = await runner(model).run(channel)

    assert record.status == "complete" and record.ticket is not None
    assert record.ticket.urgency == "medium"


@pytest.mark.parametrize(
    "text",
    [
        "oh wait, I figured it out, it was the gas canister. never mind, it works now",
        "nevermind, it's fixed",
        "olvídelo, ya funciona",
        "deixa pra lá, já funciona",
    ],
)
def test_never_mind_it_works_now_is_no_answer(text):
    assert not gives_an_answer(text)


@pytest.mark.parametrize(
    "text",
    [
        "what do you need from me?",
        "What information do you need?",
        "¿qué necesita de mí?",
        "o que você precisa?",
    ],
)
def test_asking_what_the_agent_needs_is_about_the_intake(text):
    assert asks_about_intake(text)


async def test_a_plain_no_to_the_read_back_asks_what_to_change():
    model = FakeChatModel([update(**FIELDS)] + [ModelResponse(text="Thanks!")] * 4)
    channel = ScriptedChannel([FIRST, "no"])

    await runner(model).run(channel)

    assert "change" in channel.sent[2].casefold()
    assert "NG-397842" not in channel.sent[2]  # not the whole read-back again
    assert len(model.requests) == 1  # code answered the "no"


@pytest.mark.parametrize(
    "text", ["what do I need to return it?", "¿qué necesito para devolverlo?", "o que eu preciso?"]
)
def test_asking_what_the_shop_needs_for_a_return_is_not_about_the_intake(text):
    assert not asks_about_intake(text)


async def test_after_a_plain_no_the_correction_is_read_back_and_confirmed():
    model = FakeChatModel(
        [update(**FIELDS), update(urgency="medium"), ModelResponse(text="Updated.")]
        + [ModelResponse(text="Thanks!")] * 3
    )
    channel = ScriptedChannel([FIRST, "no", NOT_URGENT, "yes"])

    record = await runner(model).run(channel)

    assert record.status == "complete" and record.ticket is not None
    assert record.ticket.urgency == "medium"
    assert "medium urgency" in channel.sent[3]  # the new read-back
