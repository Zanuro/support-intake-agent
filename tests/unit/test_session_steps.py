"""Step-wise session (PRD 002 contract 2, ADR-I): one call = one customer turn, no server memory.

Every turn below builds a NEW SessionRunner (and a new agent, summariser and chat model), as a
serverless request does; only the snapshot carries the conversation from one turn to the next.
"""

import asyncio
from datetime import UTC, datetime

import pytest

from intake_agent import session_token
from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.record import ChannelKind, Speaker
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import GREETING, SessionClosedError, SessionRunner
from intake_agent.storage import InMemoryConversationRepository, StorageError

START = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
SECRET = "test-secret-not-for-production"
DESCRIPTION = "The tent pole snapped the first time I set it up"


def update_ticket(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=arguments)])


SUBMIT = ModelResponse(tool_calls=[ToolCall(name="submit_ticket", arguments={})])

# Each customer turn with the chat-model responses that turn consumes (a fresh runner gets a
# fresh Fake scripted with only its own turn's responses).
HAPPY_PATH = [
    ("it's ng 123456", [update_ticket(order_number="ng 123456"), ModelResponse(text="Thanks!")]),
    (DESCRIPTION, [update_ticket(description=DESCRIPTION), ModelResponse(text="What kind?")]),
    (
        "it arrived broken",
        [update_ticket(category="arrived broken"), ModelResponse(text="Urgency?")],
    ),
    ("asap please", [update_ticket(urgency="asap")]),  # complete: code reads the ticket back
    ("yes", [SUBMIT]),
]
# The customer corrects the order number after the read-back: read back again, then confirmed.
CORRECTION = [
    *HAPPY_PATH[:-1],
    ("actually it's NG-654321", [update_ticket(order_number="NG-654321")]),
    ("yes", [SUBMIT]),
]
# Three turns that never give a valid order number: closed incomplete on the re-ask cap.
INCOMPLETE = [
    (said, [update_ticket(order_number="NG-12"), ModelResponse(text="Sorry, that won't work.")])
    for said in ["it's NG-12", "NG-12 I think", "NG-12, really"]
]


def fresh_runner(script, repository, clock, fallback=None):
    """A runner as one web request builds it. The summary model is the unscripted Fake, whose
    offline summary depends only on the record it is sent."""
    return SessionRunner(
        agent=IntakeAgent(FakeChatModel(script)),
        repository=repository,
        clock=clock,
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(), timeout_s=5.0),
        fallback_repository=fallback,
    )


async def test_start_greets_and_returns_a_snapshot_of_the_open_conversation():
    repository = InMemoryConversationRepository()
    runner = fresh_runner([ModelResponse(text="unused")], repository, FakeClock(START))

    started = await runner.start(ChannelKind.TEXT)

    assert started.replies == [GREETING]
    record = started.snapshot.record
    assert [(t.role, t.text) for t in record.turns] == [(Speaker.AGENT, GREETING)]
    assert record.status == "in_progress" and record.ended_at is None
    assert not started.snapshot.state.closed
    assert repository.get(record.conversation_id) == record  # saved, as after every turn


def working_stores():
    return InMemoryConversationRepository(), None


async def run_whole(turns, stores=working_stores):
    """The reference: the same conversation through `run` over a scripted channel."""
    script = [response for _, responses in turns for response in responses]
    channel = ScriptedChannel([utterance for utterance, _ in turns])
    primary, fallback = stores()
    runner = fresh_runner(script, primary, FakeClock(START), fallback)
    record = await runner.run(channel)
    return record, channel.sent


def over_the_wire(snapshot):
    """Through the browser and back, as the web API carries it between requests."""
    return session_token.decode(session_token.encode(snapshot, SECRET, START), SECRET, START)


async def run_in_steps(turns, stores=working_stores):
    """One fresh runner per turn; the clock is shared only to make timestamps comparable."""
    clock, (primary, fallback) = FakeClock(START), stores()
    step = await fresh_runner([], primary, clock, fallback).start(ChannelKind.TEXT)
    replies = list(step.replies)
    for utterance, responses in turns:
        snapshot = over_the_wire(step.snapshot)
        runner = fresh_runner(responses, primary, clock, fallback)
        step = await runner.step(snapshot, utterance)
        replies += step.replies
    return step.snapshot.record, replies


@pytest.mark.parametrize(
    "turns", [HAPPY_PATH, CORRECTION, INCOMPLETE], ids=["happy_path", "correction", "incomplete"]
)
async def test_a_conversation_driven_turn_by_turn_ends_with_the_same_record_as_run(turns):
    expected, expected_replies = await run_whole(turns)

    record, replies = await run_in_steps(turns)

    assert record == expected
    assert replies == expected_replies
    assert record.ended_at is not None and record.summary is not None  # final at the close


async def test_the_correction_and_incomplete_runs_reach_the_outcome_they_are_named_for():
    corrected, _ = await run_in_steps(CORRECTION)
    gave_up, _ = await run_in_steps(INCOMPLETE)

    assert corrected.status == "complete" and corrected.ticket is not None
    assert corrected.ticket.order_number == "NG-654321"
    assert (gave_up.status, gave_up.close_reason) == ("incomplete", "reask_cap")


async def test_a_step_on_a_closed_conversation_is_refused_and_changes_nothing():
    clock, repository = FakeClock(START), InMemoryConversationRepository()
    step = await fresh_runner([], repository, clock).start(ChannelKind.TEXT)
    step = await fresh_runner([], repository, clock).step(step.snapshot, "bye")  # closes
    closed = step.snapshot
    stored = repository.get(closed.record.conversation_id)

    with pytest.raises(SessionClosedError, match="customer_left"):
        await fresh_runner([], repository, clock).step(closed, "hello again")

    assert repository.get(closed.record.conversation_id) == stored  # no new turn, no second close


async def test_ending_an_open_conversation_closes_it_like_end_of_input_in_run():
    turns = HAPPY_PATH[:2]  # the customer leaves with category and urgency still missing
    expected, expected_replies = await run_whole(turns)  # the channel then reports end of input
    clock, repository = FakeClock(START), InMemoryConversationRepository()
    step = await fresh_runner([], repository, clock).start(ChannelKind.TEXT)
    replies = list(step.replies)
    for utterance, responses in turns:
        step = await fresh_runner(responses, repository, clock).step(step.snapshot, utterance)
        replies += step.replies

    ended = await fresh_runner([], repository, clock).end(over_the_wire(step.snapshot))

    record = ended.snapshot.record
    assert (record.status, record.close_reason) == ("abandoned", "input_ended")
    assert record == expected and replies + ended.replies == expected_replies
    assert record.summary is not None and repository.get(record.conversation_id) == record
    with pytest.raises(SessionClosedError):
        await fresh_runner([], repository, clock).end(ended.snapshot)


def broken_primary():
    return InMemoryConversationRepository(fail_with=StorageError("read-only")), (
        InMemoryConversationRepository()
    )


def both_broken():
    return InMemoryConversationRepository(fail_with=StorageError("read-only")), (
        InMemoryConversationRepository(fail_with=StorageError("no space left"))
    )


@pytest.mark.parametrize("stores", [broken_primary, both_broken], ids=["fallback", "both_fail"])
async def test_storage_failures_are_handled_across_steps_as_in_run(stores):
    expected, expected_replies = await run_whole(HAPPY_PATH, stores)

    record, replies = await run_in_steps(HAPPY_PATH, stores)

    assert record == expected  # each failure recorded once; the fallback kept once switched to
    assert replies == expected_replies  # including the closing note on where it was saved
    assert "couldn't save" in replies[-1]


class StuckSummaryModel:
    """A summary model that never answers; `called` is set once it is asked."""

    model_id = "stuck"

    def __init__(self):
        self.called = asyncio.Event()

    async def complete_json(self, messages, schema):
        self.called.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_a_step_cancelled_during_the_summary_saves_the_closed_record_then_stops():
    clock, repository = FakeClock(START), InMemoryConversationRepository()
    started = await fresh_runner([], repository, clock).start(ChannelKind.TEXT)
    summary_model = StuckSummaryModel()
    runner = SessionRunner(
        agent=IntakeAgent(FakeChatModel()),
        repository=repository,
        clock=clock,
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(summary_model, timeout_s=60),  # cancelled before the timeout
    )
    closing = asyncio.create_task(runner.step(started.snapshot, "bye"))
    await asyncio.wait_for(summary_model.called.wait(), timeout=5)

    closing.cancel()  # e.g. the platform ends the request
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(closing, timeout=5)

    stored = repository.get(started.snapshot.record.conversation_id)
    assert (stored.status, stored.close_reason) == ("abandoned", "customer_left")
    assert stored.summary is not None and stored.summary.generated_by == "fallback"
    assert stored.ended_at is not None


async def test_the_offline_fake_holds_a_conversation_with_a_fresh_model_every_turn():
    """`INTAKE_USE_FAKES=true` web conversations: every request builds a new unscripted Fake,
    which must ask for the next missing field from the conversation, not from its own memory."""
    clock, repository = FakeClock(START), InMemoryConversationRepository()
    step = await fresh_runner([], repository, clock).start(ChannelKind.TEXT)
    said = ["NG-12", "NG-123456", DESCRIPTION, "broken", "asap", "yes"]
    for utterance in said:
        step = await fresh_runner([], repository, clock).step(
            over_the_wire(step.snapshot), utterance
        )

    record = step.snapshot.record
    assert (record.status, record.close_reason) == ("complete", "confirmed")
    assert record.ticket is not None and record.ticket.order_number == "NG-123456"
    assert record.ticket.description == DESCRIPTION
