import asyncio
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.channels import EndOfInput, ScriptedChannel, Utterance
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository, StorageError

START = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)


def update_ticket(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=arguments)])


def make_runner(model, repository):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=repository,
        clock=FakeClock(START),
        ids=SequentialIds(),
    )


async def test_valid_order_number_ends_in_a_stored_complete_record():
    repository = InMemoryConversationRepository()
    model = FakeChatModel([update_ticket(order_number="ng 123456"), ModelResponse(text="Thanks!")])

    record = await make_runner(model, repository).run(ScriptedChannel(["it's ng 123456"]))

    stored = repository.get(record.conversation_id)
    assert stored.status == "complete"
    assert stored.ticket is not None
    assert stored.ticket.order_number == "NG-123456"
    assert stored.missing_fields == []
    roles = [turn.role for turn in stored.turns]
    assert roles == ["agent", "customer", "agent", "agent"]  # greeting, answer, reply, closing
    assert [turn.text for turn in stored.turns[1:3]] == ["it's ng 123456", "Thanks!"]


async def test_invalid_order_number_is_rejected_with_a_reason_then_a_valid_one_is_accepted():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(["NG-12", "NG-123456"])

    record = await make_runner(FakeChatModel(), repository).run(channel)

    stored = repository.get(record.conversation_id)
    reply_to_invalid = stored.turns[2].text
    assert "NG-12" in reply_to_invalid and "6 digits" in reply_to_invalid
    assert [(e.turn, e.proposed, e.accepted, e.reason_code) for e in stored.field_events] == [
        (1, "NG-12", False, "bad_format"),
        (3, "NG-123456", True, None),
    ]
    assert stored.ticket is not None
    assert stored.ticket.order_number == "NG-123456"
    assert stored.status == "complete"


async def test_customer_leaving_before_a_valid_order_number_is_stored_abandoned():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(["NG-12"])  # then end of input (EOF)

    record = await make_runner(FakeChatModel(), repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert stored.status == "abandoned"
    assert stored.ticket is None
    assert stored.draft.order_number is None
    assert stored.missing_fields == ["order_number"]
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

    record = await make_runner(model, repository).run(ScriptedChannel(["hi", "NG-123456"]))

    stored = repository.get(record.conversation_id)
    assert [(e.stage, e.kind) for e in stored.errors] == [("llm", "malformed_tool_call")]
    assert "drop_tables" in stored.errors[0].message
    assert stored.status == "complete"


async def test_storage_failure_is_recorded_and_the_customer_is_told_at_the_end():
    repository = InMemoryConversationRepository(fail_with=StorageError("disk full"))
    channel = ScriptedChannel(["NG-123456"])

    record = await make_runner(FakeChatModel(), repository).run(channel)

    assert record.status == "complete"
    assert record.errors and {(e.stage, e.kind) for e in record.errors} == {
        ("storage", "write_failed")
    }
    assert "disk full" in record.errors[0].message
    assert "couldn't save" in channel.sent[-1]
