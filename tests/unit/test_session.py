import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import (
    ChannelClosedError,
    ChannelProblem,
    EndOfInput,
    ScriptedChannel,
    Utterance,
)
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.intake_state import Caps
from intake_agent.domain.record import ChannelKind, ErrorStage, SttInfo
from intake_agent.llm import (
    ChatModelError,
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    FakeChatModel,
    ModelResponse,
    RateLimitedError,
    ToolCall,
)
from intake_agent.llm.fallback import DailyCaps, FallbackChatModel
from intake_agent.session import GREETING, SessionRunner
from intake_agent.storage import InMemoryConversationRepository, StorageError

START = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
DESCRIPTION = "The tent pole snapped the first time I set it up"
# Answers to the unscripted Fake, which asks for one missing field at a time, then confirms.
REST_OF_TICKET = [DESCRIPTION, "broken", "asap", "yes"]


def update_ticket(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=arguments)])


# A summary that names no order or ticket, so it is grounded in any conversation.
GENERIC_SUMMARY = {
    "summary": "The customer contacted support about an order.",
    "key_points": ["The customer talked to the intake assistant."],
    "customer_goal": "Get help with an order.",
    "next_action": "Review the record.",
}


def summariser_with(*answers, timeout_s=5.0):
    """A summariser whose model gives these answers (JSON text or a raised ChatModelError)."""
    scripted = [a if isinstance(a, (str, ChatModelError)) else json.dumps(a) for a in answers]
    return Summariser(FakeChatModel(summaries=scripted), timeout_s=timeout_s)


def make_runner(model, repository, summariser=None, fallback=None):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=repository,
        clock=FakeClock(START),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=summariser or summariser_with(GENERIC_SUMMARY),
        fallback_repository=fallback,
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
    assert "a damaged item" in stored.turns[10].text  # read back before submitting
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
    """Says `utterances`, then waits at the prompt forever, like a customer who stopped typing
    (until Ctrl-C)."""

    def __init__(self, utterances=()):
        super().__init__([])
        self._before_waiting = list(utterances)
        self.waiting = asyncio.Event()

    async def receive(self) -> Utterance | EndOfInput:
        if self._before_waiting:
            return Utterance(text=self._before_waiting.pop(0))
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


async def test_storage_failure_switches_to_the_fallback_store_and_tells_the_customer_where():
    broken = InMemoryConversationRepository(fail_with=StorageError("read-only file system"))
    fallback = InMemoryConversationRepository()
    channel = ScriptedChannel(["NG-123456", *REST_OF_TICKET])

    runner = make_runner(FakeChatModel(), broken, fallback=fallback)
    record = await runner.run(channel)

    stored = fallback.get(record.conversation_id)
    assert stored.status == "complete" and stored.summary is not None  # the final save
    assert [(e.stage, e.kind) for e in stored.errors] == [
        ("storage", "write_failed"),
        ("storage", "saved_to_fallback"),
    ]
    assert "read-only file system" in stored.errors[0].message
    assert "memory:id-1" in stored.errors[1].message
    assert runner.saved_to == "memory:id-1"
    assert "couldn't save" in channel.sent[-1] and "memory:id-1" in channel.sent[-1]


async def test_when_the_fallback_store_fails_too_each_failure_is_recorded_once_and_said():
    broken = InMemoryConversationRepository(fail_with=StorageError("read-only file system"))
    also_broken = InMemoryConversationRepository(fail_with=StorageError("no space left"))
    channel = ScriptedChannel(["NG-123456", *REST_OF_TICKET])

    runner = make_runner(FakeChatModel(), broken, fallback=also_broken)
    record = await runner.run(channel)

    assert record.status == "complete"  # the in-memory record is intact and returned
    assert [(e.stage, e.kind) for e in record.errors] == [
        ("storage", "write_failed"),
        ("storage", "fallback_write_failed"),
    ]
    assert "no space left" in record.errors[1].message
    assert runner.saved_to is None
    assert "couldn't save" in channel.sent[-1] and "contact" in channel.sent[-1]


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
            ModelResponse(tool_calls=[ToolCall(name="submit_ticket", arguments={})]),
        ]
    )

    record = await make_runner(model, repository).run(ScriptedChannel([said, "yes"]))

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
    model = FakeChatModel([ChatModelTimeoutError("no answer from Ollama in time")] * 2)
    channel = ScriptedChannel(["NG-123456", "NG-123456", *REST_OF_TICKET])

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert "sorry" in stored.turns[2].text.lower()
    assert [(e.stage, e.kind, e.message) for e in stored.errors] == [
        ("llm", "timeout", "no answer from Ollama in time (retried)"),
        ("llm", "timeout", "no answer from Ollama in time"),
    ]
    assert stored.status == "complete"
    assert stored.ticket is not None and stored.ticket.order_number == "NG-123456"


async def test_rate_limited_turn_is_recorded_and_the_customer_is_asked_to_try_again_shortly():
    """PRD 002 error matrix: hosted model 429 → its own apology, `errors[]` llm `rate_limited`,
    and the conversation goes on."""
    repository = InMemoryConversationRepository()
    limited = RateLimitedError("Rate limit reached (TPM)", retry_after_s=None)
    model = FakeChatModel([limited] * 2)
    channel = ScriptedChannel(["NG-123456", "NG-123456", *REST_OF_TICKET])

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert stored.turns[2].text == (
        "Sorry, I'm getting a lot of requests right now, please try again in a moment."
    )
    assert [(e.stage, e.kind) for e in stored.errors] == [
        ("llm", "rate_limited"),
        ("llm", "rate_limited"),
    ]
    assert stored.status == "complete"


async def test_rate_limited_turns_in_a_row_do_not_close_the_conversation_failed():
    repository = InMemoryConversationRepository()
    limited = RateLimitedError("Rate limit reached (TPM)", retry_after_s=None)
    model = FakeChatModel([limited] * 8)  # four turns: each call and its one retry are refused
    channel = ScriptedChannel([*["NG-123456"] * 5, *REST_OF_TICKET])

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert (stored.status, stored.close_reason) == ("complete", "confirmed")
    assert [e.kind for e in stored.errors] == ["rate_limited"] * 8


async def test_a_rate_limited_answer_to_the_read_back_gets_the_apology_not_another_read_back():
    repository = InMemoryConversationRepository()
    limited = RateLimitedError("Rate limit reached (TPD)", retry_after_s=None)
    model = FakeChatModel([FULL_CALL, limited, limited, update_ticket(urgency="medium")])
    channel = ScriptedChannel(
        [
            "NG 123456, the tent pole snapped on first use, asap",
            "No, the urgency should be medium.",
            "No, the urgency should be medium.",
            "Yes, correct.",
        ]
    )

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert channel.sent[2] == (
        "Sorry, I'm getting a lot of requests right now, please try again in a moment."
    )
    assert "medium urgency" in channel.sent[3]  # the resent correction is applied and read back
    assert stored.status == "complete"
    assert stored.ticket is not None and stored.ticket.urgency == "medium"


FULL_CALL = update_ticket(
    order_number="ng 123456",
    description="the tent pole snapped on first use",
    category="arrived broken",
    urgency="asap",
)
SUBMIT = ModelResponse(tool_calls=[ToolCall(name="submit_ticket", arguments={})])


async def test_read_back_then_yes_closes_complete_and_reads_the_ticket_id_back():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(
        ["NG 123456, the tent pole snapped on first use, asap", "Yes, correct"]
    )

    record = await make_runner(FakeChatModel([FULL_CALL, SUBMIT]), repository).run(channel)

    stored = repository.get(record.conversation_id)
    read_back = channel.sent[1]
    assert "NG-123456" in read_back and "a damaged item" in read_back
    assert "high urgency" in read_back and "yes" in read_back.lower()
    assert stored.status == "complete" and stored.close_reason == "confirmed"
    assert stored.ticket is not None and stored.ticket.ticket_id == "TKT-1"
    assert "TKT-1" in channel.sent[-1]
    assert len(channel.sent) == 3  # greeting, read-back, closing with the ticket id


class StallsOnTheClosingLine(ScriptedChannel):
    """Ctrl-C lands while the closing line with the spelled ticket id is being said."""

    def __init__(self, utterances):
        super().__init__(utterances)
        self.stalled = asyncio.Event()

    async def send(self, text, language=None):
        if "T K T" in text:
            self.stalled.set()
            await asyncio.Event().wait()
        await super().send(text)


async def test_ctrl_c_during_the_confirmed_closing_line_keeps_the_submitted_ticket():
    repository = InMemoryConversationRepository()
    channel = StallsOnTheClosingLine(
        ["NG 123456, the tent pole snapped on first use, asap", "Yes, correct"]
    )
    runner = make_runner(FakeChatModel([FULL_CALL, SUBMIT]), repository)
    session = asyncio.create_task(runner.run(channel))
    await asyncio.wait_for(channel.stalled.wait(), timeout=5)

    session.cancel()  # what asyncio.run does on Ctrl-C
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(session, timeout=5)

    stored = repository.get("id-1")
    assert (stored.status, stored.close_reason) == ("complete", "confirmed")
    assert stored.ticket is not None and stored.ticket.ticket_id == "TKT-1"
    assert len(channel.sent) == 2  # greeting, read-back: never "not submitted" afterwards


async def test_a_correction_answered_only_in_prose_is_never_confirmed_by_a_later_thanks():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(
        [
            "NG 123456, the tent pole snapped on first use, asap",
            "Actually please make it medium urgency",
            "great, thanks",
        ]
    )
    prose_only = ModelResponse(text="Done, I've changed it to medium urgency.")
    model = FakeChatModel([FULL_CALL, prose_only, SUBMIT])

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    reply_to_correction = channel.sent[2]
    assert "changed it to medium" not in reply_to_correction  # the model's claim is never said
    # The stated urgency is saved by code (TASK-025) and read back for the customer to confirm.
    assert "medium urgency" in reply_to_correction
    assert "Is that all correct" in reply_to_correction
    if stored.ticket is not None:  # confirmed only what was just read back
        assert stored.ticket.urgency == "medium"


async def test_a_plain_yes_to_the_read_back_is_submitted_by_code_without_a_model_call():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(
        ["NG 123456, the tent pole snapped on first use, asap", "Yes, correct."]
    )
    model = FakeChatModel([FULL_CALL])  # no submit_ticket scripted: code must do it

    record = await make_runner(model, repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert (stored.status, stored.close_reason) == ("complete", "confirmed")
    assert stored.ticket is not None and "TKT-1" in channel.sent[-1]
    assert len(model.requests) == 1  # only the first turn asked the model


def make_capped_runner(model, repository, caps):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=repository,
        clock=FakeClock(START),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=summariser_with(GENERIC_SUMMARY),
        caps=caps,
    )


async def run_with_fake(utterances, model=None):
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(utterances)
    record = await make_runner(model or FakeChatModel(), repository).run(channel)
    return repository.get(record.conversation_id), channel


async def test_correction_after_the_read_back_replaces_the_value_and_is_read_back_again():
    stored, channel = await run_with_fake(
        ["NG-123456", *REST_OF_TICKET[:-1], "actually it's NG-654321", "yes"]
    )

    assert "NG-654321" in channel.sent[-2] and "a damaged item" in channel.sent[-2]
    assert stored.status == "complete"
    assert stored.ticket is not None and stored.ticket.order_number == "NG-654321"
    order_events = [
        (e.proposed, e.accepted) for e in stored.field_events if e.field == "order_number"
    ]
    assert order_events == [("NG-123456", True), ("NG-654321", True)]  # old value kept


async def test_customer_who_cannot_give_the_order_number_is_closed_incomplete_on_the_cap():
    stored, channel = await run_with_fake(["I don't know it", "no idea", "I really can't find it"])

    assert stored.status == "incomplete" and stored.close_reason == "reask_cap"
    assert stored.missing_fields == ["order_number", "description", "category", "urgency"]
    assert stored.ticket is None
    closing = channel.sent[-1]
    assert "order number, description, kind of problem and urgency" in closing
    assert len(channel.sent) == 4  # greeting, two re-asks, the closing line (no re-ask after it)


@pytest.mark.parametrize(
    "utterances",
    [["NG-123456", "bye"], ["NG-123456", *REST_OF_TICKET[:-1], "ok thanks, bye"]],
    ids=["collecting", "confirming"],
)
async def test_bye_closes_abandoned_without_asking_the_model(utterances):
    model = FakeChatModel()

    stored, channel = await run_with_fake(utterances, model)

    assert stored.status == "abandoned" and stored.close_reason == "customer_left"
    assert stored.ticket is None
    assert "stop here" in channel.sent[-1] and "saved" in channel.sent[-1]
    asked_about_bye = [r for r in model.requests if r[-1].content == utterances[-1]]
    assert asked_about_bye == []


async def test_end_of_input_closes_abandoned_with_its_own_reason():
    stored, _ = await run_with_fake(["NG-123456"])

    assert (stored.status, stored.close_reason) == ("abandoned", "input_ended")


async def test_the_turn_cap_closes_incomplete_and_states_the_missing_fields():
    repository = InMemoryConversationRepository()
    channel = ScriptedChannel(["NG-123456", DESCRIPTION, "hmm"])
    runner = make_capped_runner(FakeChatModel(), repository, Caps(max_customer_turns=3))

    record = await runner.run(channel)

    stored = repository.get(record.conversation_id)
    assert (stored.status, stored.close_reason) == ("incomplete", "turn_cap")
    assert "kind of problem and urgency" in channel.sent[-1]
    assert stored.metadata.caps["max_customer_turns"] == 3


async def test_the_llm_call_cap_on_two_turns_in_a_row_closes_incomplete():
    looping = [update_ticket(order_number="NG-12")] * 6  # never stops calling the tool
    stored, channel = await run_with_fake(["NG-12", "NG-12 again"], FakeChatModel(looping))

    assert (stored.status, stored.close_reason) == ("incomplete", "llm_call_cap")
    assert [e.kind for e in stored.errors] == ["llm_call_cap_exceeded"] * 2
    assert "technical trouble" in channel.sent[-1] and "order number" in channel.sent[-1]


async def test_end_conversation_from_the_model_closes_with_the_line_written_by_code():
    end = ModelResponse(
        tool_calls=[ToolCall(name="end_conversation", arguments={"reason": "out_of_scope"})]
    )
    stored, channel = await run_with_fake(
        ["Can you sell me a car?", "I only want a car."],
        FakeChatModel([end, ModelResponse(text="I handle gear support."), end]),
    )

    assert (stored.status, stored.close_reason) == ("incomplete", "out_of_scope")
    assert "isn't something I can file" in channel.sent[-1]


async def test_a_refused_submit_is_recorded_and_the_customer_is_asked_to_confirm():
    stored, channel = await run_with_fake(
        ["NG-123456", *REST_OF_TICKET[:-1], "hmm, not sure", "yes"]
    )

    assert [(e.kind, e.message.split(":")[0]) for e in stored.errors] == [
        ("submit_refused", "no_clear_yes")
    ]
    # an answer that isn't a clear yes gets the ticket read back again, by code
    assert "Is that all correct" in channel.sent[-2] and "Ask the customer" not in channel.sent[-2]
    assert stored.status == "complete"


@pytest.mark.parametrize(
    ("utterances", "status"),
    [
        (["NG-123456", *REST_OF_TICKET], "complete"),
        (["I don't know it", "no idea", "I really can't find it"], "incomplete"),
        (["NG-123456"], "abandoned"),  # then end of input
    ],
)
async def test_every_closed_record_stores_a_summary_with_key_points(utterances, status):
    stored, _ = await run_with_fake(utterances)

    assert stored.status == status
    assert stored.summary is not None
    assert stored.summary.generated_by == "llm"
    assert stored.summary.key_points == GENERIC_SUMMARY["key_points"]
    assert stored.summary_error is None


async def test_failed_summary_still_saves_the_record_with_a_fallback_summary_and_an_error():
    repository = InMemoryConversationRepository()
    summariser = summariser_with(ChatModelUnavailableError("Ollama is not reachable"))
    channel = ScriptedChannel(["NG-123456", *REST_OF_TICKET])

    record = await make_runner(FakeChatModel(), repository, summariser).run(channel)

    stored = repository.get(record.conversation_id)
    assert stored.status == "complete"
    assert stored.summary is not None and stored.summary.generated_by == "fallback"
    assert stored.ticket is not None and stored.ticket.ticket_id in stored.summary.summary
    assert stored.summary_error is not None and "Ollama is not reachable" in stored.summary_error
    [error] = stored.errors
    assert (error.stage, error.kind) == ("llm", "summary_unavailable")


class SilentSummaryModel:
    """A summary model that never answers."""

    model_id = "silent"

    async def complete_json(self, messages, schema):
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_ctrl_c_close_attempts_the_summary_under_the_short_timeout_then_saves():
    repository = InMemoryConversationRepository()
    channel = WaitingChannel(["NG-123456"])
    summariser = Summariser(SilentSummaryModel(), timeout_s=0.01)
    runner = make_runner(FakeChatModel(), repository, summariser)
    session = asyncio.create_task(runner.run(channel))
    await asyncio.wait_for(channel.waiting.wait(), timeout=5)

    session.cancel()  # what asyncio.run does on Ctrl-C
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(session, timeout=5)

    stored = repository.get("id-1")
    assert stored.status == "abandoned"
    assert stored.summary is not None and stored.summary.generated_by == "fallback"
    assert [e.kind for e in stored.errors] == ["summary_timeout"]


async def test_model_down_for_three_turns_in_a_row_closes_failed_with_a_goodbye_and_is_saved():
    repository = InMemoryConversationRepository()
    outage = ChatModelUnavailableError("Ollama is not reachable")
    model = FakeChatModel([outage] * 6)  # every call and every retry fails
    summariser = summariser_with(outage)
    channel = ScriptedChannel(["NG-123456", "NG-123456 again", "hello?", "never asked"])

    record = await make_runner(model, repository, summariser).run(channel)

    stored = repository.get(record.conversation_id)
    assert (stored.status, stored.close_reason) == ("failed", "model_failure")
    assert all("sorry" in line.lower() for line in channel.sent[1:3])
    assert "technical" in channel.sent[-1] and "Goodbye" in channel.sent[-1]
    assert len(channel.sent) == 4  # greeting, two apologies, the goodbye; no 4th turn read
    assert [e.kind for e in stored.errors] == [*["unavailable"] * 6, "summary_unavailable"]
    assert stored.summary is not None and stored.summary.generated_by == "fallback"
    assert "could not be reached" in stored.summary.summary
    assert stored.ended_at is not None


class StuckChatModel:
    """A chat model that never answers (a hung model call); `called` is set once it is asked."""

    model_id = "stuck"

    def __init__(self):
        self.called = asyncio.Event()

    async def complete(self, messages, tools):
        self.called.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_ctrl_c_during_a_model_call_saves_an_abandoned_record_with_the_customer_turn():
    repository = InMemoryConversationRepository()
    model = StuckChatModel()
    runner = make_runner(model, repository)
    session = asyncio.create_task(runner.run(WaitingChannel(["NG-123456"])))
    await asyncio.wait_for(model.called.wait(), timeout=5)

    session.cancel()  # what asyncio.run does on Ctrl-C
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(session, timeout=5)

    stored = repository.get("id-1")
    assert (stored.status, stored.close_reason) == ("abandoned", "input_ended")
    assert [t.text for t in stored.turns if t.role == "customer"] == ["NG-123456"]
    assert stored.summary is not None and stored.ended_at is not None


class StuckSummaryModel(SilentSummaryModel):
    def __init__(self):
        self.called = asyncio.Event()

    async def complete_json(self, messages, schema):
        self.called.set()
        return await super().complete_json(messages, schema)


async def test_ctrl_c_during_the_summary_still_saves_the_record_with_the_fallback_summary():
    repository = InMemoryConversationRepository()
    summary_model = StuckSummaryModel()
    summariser = Summariser(summary_model, timeout_s=60)  # Ctrl-C comes before the timeout
    runner = make_runner(FakeChatModel(), repository, summariser)
    session = asyncio.create_task(runner.run(ScriptedChannel(["NG-123456", *REST_OF_TICKET])))
    await asyncio.wait_for(summary_model.called.wait(), timeout=5)

    session.cancel()  # Ctrl-C while the summary model is thinking
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(session, timeout=5)

    stored = repository.get("id-1")
    assert stored.status == "complete"  # the conversation itself had already closed
    assert stored.summary is not None and stored.summary.generated_by == "fallback"
    assert stored.summary_error is not None and "interrupted" in stored.summary_error
    assert [(e.stage, e.kind) for e in stored.errors] == [("llm", "summary_interrupted")]
    assert stored.ended_at is not None


class OutputClosesAfterGreeting(ScriptedChannel):
    """The customer's reader went away after the greeting (stdout piped into `head -1`)."""

    async def send(self, text, language=None):
        if self.sent:
            raise ChannelClosedError("the output is closed (BrokenPipeError)")
        await super().send(text)


async def test_a_closed_output_closes_the_conversation_abandoned_and_saves_it_quietly():
    repository = InMemoryConversationRepository()
    channel = OutputClosesAfterGreeting(["NG-123456", "never read"])

    record = await make_runner(FakeChatModel(), repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert (stored.status, stored.close_reason) == ("abandoned", "input_ended")
    assert [(e.stage, e.kind) for e in stored.errors] == [("channel", "output_closed")]
    assert "BrokenPipeError" in stored.errors[0].message
    assert stored.turns[-1].role == "customer"  # replies it could not deliver are not stored
    assert stored.summary is not None and stored.ended_at is not None


async def test_a_spoken_utterance_keeps_how_it_was_heard_on_the_customer_turn():
    repository = InMemoryConversationRepository()
    heard = SttInfo(confidence=0.82, language="en", audio_ms=3100)
    channel = ScriptedChannel([Utterance(text="ng 123456", stt=heard)], kind=ChannelKind.VOICE)

    record = await make_runner(FakeChatModel(), repository).run(channel)

    stored = repository.get(record.conversation_id)
    assert stored.channel == "voice"
    assert stored.turns[1].stt == heard
    assert stored.turns[0].stt is None and stored.turns[2].stt is None  # agent turns


async def test_the_record_language_is_the_language_the_customer_was_heard_speaking():
    repository = InMemoryConversationRepository()
    heard = SttInfo(confidence=0.8, language="es", audio_ms=2800)
    channel = ScriptedChannel([Utterance(text="mi pedido es NG-123456", stt=heard)])

    record = await make_runner(FakeChatModel(), repository).run(channel)

    assert repository.get(record.conversation_id).language == "es"


class AskedToRepeatChannel(ScriptedChannel):
    """A voice channel that heard nothing at first and asked the customer to say it again."""

    def __init__(self, utterances):
        super().__init__(utterances, kind=ChannelKind.VOICE)
        self._problems = [
            ChannelProblem(
                stage=ErrorStage.STT,
                kind="empty_transcript",
                message="2.1 s, no words",
                failure=False,
            )
        ]

    def take_problems(self):
        problems, self._problems = self._problems, []
        return problems


async def test_problems_the_channel_recovered_from_are_recorded_in_errors():
    repository = InMemoryConversationRepository()

    record = await make_runner(FakeChatModel(), repository).run(AskedToRepeatChannel(["bye"]))

    stored = repository.get(record.conversation_id)
    assert [(e.stage, e.kind, e.message) for e in stored.errors] == [
        ("stt", "empty_transcript", "2.1 s, no words")
    ]


class VoiceFailsOnEverySendChannel(ScriptedChannel):
    """Replies still show on screen, but the voice fails each time."""

    def __init__(self, utterances):
        super().__init__(utterances, kind=ChannelKind.VOICE)
        self._problems = []

    async def send(self, text, language=None):
        await super().send(text)
        self._problems.append(
            ChannelProblem(stage=ErrorStage.TTS, kind="synthesis_failed", message="no voice")
        )

    def take_problems(self):
        problems, self._problems = self._problems, []
        return problems


async def test_a_voice_failure_on_the_saved_elsewhere_note_is_recorded_too():
    broken = InMemoryConversationRepository(fail_with=StorageError("read-only file system"))
    fallback = InMemoryConversationRepository()
    channel = VoiceFailsOnEverySendChannel(["bye"])

    record = await make_runner(FakeChatModel(), broken, fallback=fallback).run(channel)

    stored = fallback.get(record.conversation_id)
    assert "memory:id-1" in channel.sent[-1]  # the note was sent (shown on screen)
    tts_failures = [e for e in stored.errors if e.stage == "tts"]
    assert len(tts_failures) == len(channel.sent) == 3  # greeting, goodbye, note


class SpeechModelsChannel(ScriptedChannel):
    @property
    def models(self):
        return {"stt": "faster-whisper:small", "tts": "kokoro:kokoro-v1.0.int8.onnx"}


async def test_the_speech_models_a_channel_uses_are_recorded_in_the_metadata():
    repository = InMemoryConversationRepository()

    record = await make_runner(FakeChatModel(), repository).run(SpeechModelsChannel(["bye"]))

    assert repository.get(record.conversation_id).metadata.models == {
        "chat": "fake-scripted",
        "summary": "fake-scripted",
        "stt": "faster-whisper:small",
        "tts": "kokoro:kokoro-v1.0.int8.onnx",
    }


async def test_speech_that_was_not_understood_is_logged_below_warning(caplog):
    """Asking a customer to repeat is ordinary: no WARNING line in the middle of a voice chat."""
    caplog.set_level(logging.INFO, logger="intake_agent")
    repository = InMemoryConversationRepository()
    channel = AskedToRepeatChannel(["bye"])

    await make_runner(FakeChatModel(), repository).run(channel)

    [logged] = [r for r in caplog.records if "empty_transcript" in r.getMessage()]
    assert logged.levelno == logging.INFO


class NamedFake(FakeChatModel):
    def __init__(self, model_id, script=(), summaries=()):
        super().__init__(script, summaries)
        self.model_id = model_id


async def test_turns_and_the_summary_a_fallback_model_answered_are_noted_in_the_record():
    """TASK-022: the primary hits its daily cap on the first call; every later call (turns and
    the summary) skips it. The record keeps naming the primary in `metadata.models` and says, per
    turn and for the summary, which model answered and why (INFO entries, schema v1 unchanged)."""
    repository = InMemoryConversationRepository()
    daily_cap = RateLimitedError("HTTP 429: tokens per day (TPD): Limit 200000", retry_after_s=690)
    chain = FallbackChatModel(
        [NamedFake("groq:primary", [daily_cap]), NamedFake("groq:backup")],
        DailyCaps(FakeClock(START, tick=timedelta(0))),
    )
    channel = ScriptedChannel(["NG-123456", *REST_OF_TICKET])
    runner = make_runner(chain, repository, Summariser(chain, timeout_s=5))

    record = await runner.run(channel)

    stored = repository.get(record.conversation_id)
    assert (stored.status, stored.metadata.models["chat"]) == ("complete", "groq:primary")
    capped = "groq:primary skipped: daily cap until 10:11:30 UTC"
    assert [(e.stage, e.kind, e.message) for e in stored.errors] == [
        ("llm", "model_fallback", "answered by groq:backup (groq:primary rate limited: daily cap)"),
        *[("llm", "model_fallback", f"answered by groq:backup ({capped})")] * 3,
        ("llm", "model_fallback", f"summary answered by groq:backup ({capped})"),
    ]
    assert stored.summary is not None and stored.summary.generated_by == "llm"
