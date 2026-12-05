import asyncio
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.channels import EndOfInput, ScriptedChannel, Utterance
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import ChatModelTimeoutError, FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import GREETING, SessionRunner
from intake_agent.storage import InMemoryConversationRepository, StorageError

START = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
DESCRIPTION = "The tent pole snapped the first time I set it up"
# Answers to the unscripted Fake, which asks for one missing field at a time.
REST_OF_TICKET = [DESCRIPTION, "broken", "asap"]


def update_ticket(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=arguments)])


def make_runner(model, repository):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=repository,
        clock=FakeClock(START),
        ids=SequentialIds(),
    )


async def test_valid_order_number_alone_does_not_close_the_conversation():
    repository = InMemoryConversationRepository()
    model = FakeChatModel([update_ticket(order_number="ng 123456"), ModelResponse(text="Thanks!")])

    record = await make_runner(model, repository).run(ScriptedChannel(["it's ng 123456"]))

    stored = repository.get(record.conversation_id)
    assert stored.status == "abandoned"  # the customer left before giving the rest
    assert stored.ticket is None
    assert stored.draft.order_number == "NG-123456"
    assert stored.missing_fields == ["description", "category", "urgency"]


async def test_invalid_order_number_is_rejected_with_a_reason_then_a_valid_one_is_accepted():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(["NG-12", "NG-123456", *REST_OF_TICKET])

    record = await make_runner(FakeChatModel(), repository).run(channel)

    stored = repository.get(record.conversation_id)
    reply_to_invalid = stored.turns[2].text
    assert "NG-12" in reply_to_invalid and "6 digits" in reply_to_invalid
    assert [(e.turn, e.proposed, e.accepted, e.reason_code) for e in stored.field_events] == [
        (1, "NG-12", False, "wrong_length"),
        (3, "NG-123456", True, None),
        (5, DESCRIPTION, True, None),
        (7, "broken", True, None),
        (9, "asap", True, None),
    ]
    assert stored.status == "complete"
    assert stored.ticket is not None
    assert stored.ticket.order_number == "NG-123456"
    assert (stored.ticket.category, stored.ticket.urgency) == ("damaged_item", "high")
    assert stored.ticket.description == DESCRIPTION


async def test_customer_leaving_before_a_valid_order_number_is_stored_abandoned():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(["NG-12"])  # then end of input (EOF)

    record = await make_runner(FakeChatModel(), repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert stored.status == "abandoned"
    assert stored.ticket is None
    assert stored.draft.order_number is None
    assert stored.missing_fields == ["order_number", "description", "category", "urgency"]
    assert stored.ended_at is not None
    assert "saved" in channel.sent[-1]


class WaitingChannel(ScriptedChannel):
    """Waits at the prompt forever, like a customer who never types (until Ctrl-C)."""

    def __init__(self):
        super().__init__([])
        self.waiting = asyncio.Event()

    async def receive(self) -> Utterance | EndOfInput:
        self.waiting.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_ctrl_c_at_the_prompt_saves_an_abandoned_record_and_propagates():
    repository = InMemoryConversationRepository()
    channel = WaitingChannel()
    session = asyncio.create_task(make_runner(FakeChatModel(), repository).run(channel))
    await channel.waiting.wait()

    session.cancel()  # what asyncio.run does on Ctrl-C
    with pytest.raises(asyncio.CancelledError):
        await session

    stored = repository.get("id-1")
    assert stored.status == "abandoned"
    assert stored.ended_at is not None


async def test_malformed_tool_call_is_recorded_in_errors_and_the_conversation_goes_on():
    repository = InMemoryConversationRepository()
    bad_call = ModelResponse(tool_calls=[ToolCall(name="drop_tables", arguments={})])
    model = FakeChatModel([bad_call, ModelResponse(text="Sorry, which order?")])

    channel = ScriptedChannel(["hi", "NG-123456", *REST_OF_TICKET])

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert [(e.stage, e.kind) for e in stored.errors] == [("llm", "malformed_tool_call")]
    assert "drop_tables" in stored.errors[0].message
    assert stored.status == "complete"


async def test_storage_failure_is_recorded_and_the_customer_is_told_at_the_end():
    repository = InMemoryConversationRepository(fail_with=StorageError("disk full"))
    channel = ScriptedChannel(["NG-123456", *REST_OF_TICKET])

    record = await make_runner(FakeChatModel(), repository).run(channel)

    assert record.status == "complete"
    assert record.errors and {(e.stage, e.kind) for e in record.errors} == {
        ("storage", "write_failed")
    }
    assert "disk full" in record.errors[0].message
    assert "couldn't save" in channel.sent[-1]


async def test_one_message_with_several_fields_fills_them_all_in_one_turn():
    repository = InMemoryConversationRepository()
    said = "Order ng 123456 arrived broken, the tent pole snapped on first use. I need it asap!"
    model = FakeChatModel(
        [
            update_ticket(
                order_number="ng 123456",
                description="the tent pole snapped on first use",
                category="arrived broken",
                urgency="asap",
            ),
            ModelResponse(text="Thanks, I've got all of that."),
        ]
    )

    record = await make_runner(model, repository).run(ScriptedChannel([said]))

    stored = repository.get(record.conversation_id)
    assert [(e.turn, e.field, e.accepted) for e in stored.field_events] == [
        (1, "order_number", True),
        (1, "description", True),
        (1, "category", True),
        (1, "urgency", True),
    ]
    assert stored.missing_fields == []
    assert stored.status == "complete"
    assert stored.ticket is not None
    assert stored.ticket.model_dump(exclude={"ticket_id"}) == {
        "order_number": "NG-123456",
        "description": "the tent pole snapped on first use",
        "category": "damaged_item",
        "urgency": "high",
        "customer_name": None,
        "contact_email": None,
    }


async def test_greeting_tells_the_customer_what_the_agent_needs():
    channel = ScriptedChannel([])

    await make_runner(FakeChatModel(), InMemoryConversationRepository()).run(channel)

    greeting = channel.sent[0].lower()
    assert all(need in greeting for need in ["order number", "what went wrong", "how urgent"])


async def test_second_turn_sends_the_model_the_earlier_turns_and_a_brief_of_the_rejection():
    model = FakeChatModel(
        [
            update_ticket(order_number="NG-12"),
            ModelResponse(text="That needs 6 digits."),
            ModelResponse(text="Could you check the number?"),
        ]
    )
    channel = ScriptedChannel(["my order is NG-12", "I'm not sure"])

    await make_runner(model, InMemoryConversationRepository()).run(channel)

    second_turn = [(m.role, m.content) for m in model.requests[-1]]
    assert second_turn[1:4] == [
        ("assistant", GREETING),
        ("user", "my order is NG-12"),
        ("assistant", "That needs 6 digits."),
    ]
    brief_role, brief = second_turn[4]
    assert brief_role == "system" and 'order_number "NG-12" (wrong_length)' in brief
    assert second_turn[5] == ("user", "I'm not sure")


async def test_model_timeout_mid_conversation_is_recorded_and_the_conversation_goes_on():
    repository = InMemoryConversationRepository()
    model = FakeChatModel([ChatModelTimeoutError("no answer from Ollama in time")])
    channel = ScriptedChannel(["NG-123456", "NG-123456", *REST_OF_TICKET])

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert "sorry" in stored.turns[2].text.lower()
    assert [(e.stage, e.kind, e.message) for e in stored.errors] == [
        ("llm", "timeout", "no answer from Ollama in time")
    ]
    assert stored.status == "complete"
    assert stored.ticket is not None and stored.ticket.order_number == "NG-123456"
