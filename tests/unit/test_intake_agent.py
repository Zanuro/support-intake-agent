import json
import time
from datetime import UTC, datetime

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.prompts import SYSTEM_PROMPT, TOOL_NUDGE
from intake_agent.agent.replies import read_back
from intake_agent.agent.state_brief import render_state_brief
from intake_agent.domain.intake_state import IntakeState, Phase
from intake_agent.domain.record import FieldEvent, Turn
from intake_agent.domain.ticket import TicketDraft
from intake_agent.llm import (
    BadModelResponseError,
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    FakeChatModel,
    Fallback,
    ModelNotFoundError,
    ModelResponse,
    RateLimitedError,
    Role,
    ToolCall,
)


def said(draft, text):
    """The state at the start of a turn in which the customer said `text`."""
    return IntakeState(draft=draft).begin_turn(text)


def update_ticket(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=arguments)])


async def test_order_number_proposed_through_the_tool_is_accepted_into_the_draft():
    model = FakeChatModel([update_ticket(order_number="ng 123456"), ModelResponse(text="Got it.")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "it's ng 123456"))

    assert outcome.draft.order_number == "NG-123456"
    assert outcome.reply == "Got it."
    assert [(r.field, r.accepted) for r in outcome.field_results] == [("order_number", True)]


def last_tool_result(model):
    tool_messages = [m for m in model.requests[-1] if m.role == Role.TOOL]
    return json.loads(tool_messages[-1].content)


async def test_rejected_order_number_goes_back_to_the_model_with_reason_and_is_not_stored():
    model = FakeChatModel([update_ticket(order_number="NG-12"), ModelResponse(text="Hmm?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "NG-12"))

    assert outcome.draft.order_number is None
    assert [(r.field, r.accepted) for r in outcome.field_results] == [("order_number", False)]
    result = last_tool_result(model)
    assert result["accepted"] == {}
    assert result["rejected"][0]["reason_code"] == "wrong_length"
    assert "6 digits" in result["rejected"][0]["hint"]
    assert result["missing"] == ["order_number", "description", "category", "urgency"]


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

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hello"))

    assert outcome.draft == TicketDraft()
    assert outcome.field_results == []
    assert outcome.reply == "Sorry?"
    assert "error" in last_tool_result(model)
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


async def test_model_that_never_stops_calling_tools_is_cut_off_with_a_fallback_reply():
    model = FakeChatModel([update_ticket(order_number="NG-12")] * 10)

    outcome = await IntakeAgent(model, max_llm_calls=3).respond(said(TicketDraft(), "NG-12"))

    assert len(model.requests) == 3
    assert "order number" in outcome.reply
    assert "6 digits" in outcome.reply  # the fallback still uses the last rejection's hint
    assert [p.kind for p in outcome.problems] == ["llm_call_cap_exceeded"]


async def test_a_reply_cut_off_mid_sentence_is_asked_for_again_in_full():
    """TASK-053: seen live on the fallback model ("Muy bien, gracias. ¿En qué puedo ayud")."""
    full = "Muy bien, gracias. ¿En qué puedo ayudarle? ¿Me dice su número de pedido?"
    model = FakeChatModel(
        [ModelResponse(text="Muy bien, gracias. ¿En qué puedo ayud"), ModelResponse(text=full)]
    )

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "¿qué tal?"), language="es")

    assert outcome.reply == full
    assert [p.kind for p in outcome.problems] == ["cut_off_reply"]
    asked_again = model.requests[1]
    assert asked_again[-2].role == Role.ASSISTANT
    assert asked_again[-1].role == Role.SYSTEM and "cut off" in asked_again[-1].content


async def test_a_reply_cut_off_twice_is_replaced_by_a_fallback_reply_built_from_state():
    model = FakeChatModel([ModelResponse(text="Thanks! Before we go on, tell me the")] * 3)

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hi, are you a bot?"))

    assert "order number" in outcome.reply
    assert "Before we go on" not in outcome.reply
    assert len(model.requests) == 2
    assert [p.kind for p in outcome.problems] == ["cut_off_reply", "cut_off_reply"]


async def test_empty_model_reply_is_replaced_by_a_fallback_reply_built_from_state():
    model = FakeChatModel([ModelResponse(text="   ")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hi"))

    assert "order number" in outcome.reply
    assert [p.kind for p in outcome.problems] == ["empty_reply"]


async def test_several_fields_in_one_call_are_validated_together_and_reported_back():
    model = FakeChatModel(
        [
            update_ticket(order_number="NG 123-456", category="late", urgency="purple"),
            ModelResponse(text="Noted. How urgent is it?"),
        ]
    )

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "NG 123-456 is late"))

    assert outcome.draft.order_number == "NG-123456"
    assert outcome.draft.category == "shipping_delay"
    result = last_tool_result(model)
    assert result["accepted"] == {"order_number": "NG-123456", "category": "shipping_delay"}
    assert [(r["field"], r["reason_code"]) for r in result["rejected"]] == [
        ("urgency", "unknown_value")
    ]
    assert result["missing"] == ["description", "urgency"]


async def test_unknown_field_name_is_refused_with_the_list_of_allowed_fields():
    call = ToolCall(name="update_ticket", arguments={"order_number": "NG-123456", "phone": "555"})
    model = FakeChatModel([ModelResponse(tool_calls=[call]), ModelResponse(text="Sorry?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "NG-123456, call me on 555"))

    assert outcome.draft == TicketDraft()  # the whole call is refused; nothing is stored
    error = last_tool_result(model)["error"]
    assert "phone" in error
    for field in ["order_number", "description", "category", "urgency", "contact_email"]:
        assert field in error


@pytest.mark.parametrize(
    ("arguments", "named_field"),
    [
        ({"order_number": 123456}, "order_number"),
        ({"urgency": ["high"]}, "urgency"),
        ({"description": {"text": "broken"}}, "description"),
    ],
)
async def test_wrong_typed_value_is_refused_naming_the_field(arguments, named_field):
    call = ToolCall(name="update_ticket", arguments=arguments)
    model = FakeChatModel([ModelResponse(tool_calls=[call]), ModelResponse(text="Sorry?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hello"))

    assert outcome.draft == TicketDraft()
    error = last_tool_result(model)["error"]
    assert named_field in error and "string" in error
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


async def test_update_ticket_without_any_field_is_refused_as_a_tool_error():
    model = FakeChatModel([update_ticket(), ModelResponse(text="Sorry?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hello"))

    assert "at least one field" in last_tool_result(model)["error"]
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


@pytest.mark.parametrize(
    ("draft", "asks_about"),
    [
        (TicketDraft(), "order number"),
        (TicketDraft(order_number="NG-123456"), "what went wrong"),
        (TicketDraft(order_number="NG-123456", description="Tent pole snapped"), "kind of problem"),
        (
            TicketDraft(order_number="NG-1", description="Pole snapped", category="damaged_item"),
            "how urgent",
        ),
    ],
)
async def test_fallback_reply_asks_for_the_next_missing_field_in_plain_words(draft, asks_about):
    model = FakeChatModel([ModelResponse(text="")])

    outcome = await IntakeAgent(model).respond(said(draft, "hmm"))

    assert asks_about in outcome.reply.lower()


async def test_unreadable_tool_call_goes_back_to_the_model_as_a_tool_error_and_is_not_stored():
    unreadable = ToolCall(
        name="update_ticket",
        arguments={},
        parse_error='the tool call is not valid JSON: {"order_number": "NG-1',
    )
    model = FakeChatModel([ModelResponse(tool_calls=[unreadable]), ModelResponse(text="Sorry?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "NG-123456"))

    assert outcome.draft == TicketDraft()
    assert outcome.field_results == []
    error = last_tool_result(model)["error"]
    assert "not valid JSON" in error and "Nothing was saved" in error
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


@pytest.mark.parametrize(
    "failure",
    [
        ChatModelTimeoutError("no answer in 60 s"),
        ChatModelUnavailableError("Ollama is not reachable. Start it with: ollama serve"),
        ModelNotFoundError("ollama pull qwen3:8b"),
        BadModelResponseError("unreadable answer"),
    ],
)
async def test_model_failing_again_on_the_retry_gives_an_apology_and_records_both(failure):
    model = FakeChatModel([failure, failure])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "my order is NG-123456"))

    assert outcome.draft == TicketDraft()
    assert "sorry" in outcome.reply.lower() and "again" in outcome.reply.lower()
    assert outcome.model_failed
    assert [(p.kind, p.message) for p in outcome.problems] == [
        (failure.kind, f"{failure} (retried)"),
        (failure.kind, str(failure)),
    ]


async def test_model_failure_after_an_accepted_value_keeps_it_and_asks_for_the_next_field():
    model = FakeChatModel(
        [update_ticket(order_number="NG-123456"), *[ChatModelTimeoutError("no answer in 60 s")] * 2]
    )

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "my order is NG-123456"))

    assert outcome.draft.order_number == "NG-123456"
    assert "what went wrong" in outcome.reply.lower()
    assert "say it again" not in outcome.reply.lower()
    assert outcome.model_failed
    assert [p.kind for p in outcome.problems] == ["timeout", "timeout"]


async def test_a_failed_model_call_is_retried_once_before_the_customer_hears_an_apology():
    model = FakeChatModel(
        [
            ChatModelUnavailableError("Ollama is not reachable"),
            update_ticket(order_number="NG-123456"),
            ModelResponse(text="Thanks! What went wrong?"),
        ]
    )

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "my order is NG-123456"))

    assert outcome.draft.order_number == "NG-123456"
    assert outcome.reply == "Thanks! What went wrong?"
    assert not outcome.model_failed
    assert [(p.kind, p.message) for p in outcome.problems] == [
        ("unavailable", "Ollama is not reachable (retried)")
    ]


RATE_LIMIT_REPLY = (
    "The demo's AI has reached its shared usage limit. Resend your last message later. "
    "To request human review now, say “I want to speak to a person.”"
)


async def test_rate_limited_again_on_the_retry_asks_to_try_again_in_a_moment():
    """PRD 002 error matrix: a hosted model's 429 gets its own apology, not "say it again"."""
    limited = RateLimitedError("Rate limit reached (TPM)", retry_after_s=None)
    model = FakeChatModel([limited, limited])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "my order is NG-123456"))

    assert outcome.reply == RATE_LIMIT_REPLY
    assert outcome.model_busy and not outcome.model_failed  # a quota, not an outage
    assert [p.kind for p in outcome.problems] == ["rate_limited", "rate_limited"]


@pytest.mark.parametrize(
    ("language", "wait", "try_again", "human"),
    [
        ("es", 72, "Vuelva a enviar su último mensaje en unos 2 minutos.", "revisión humana"),
        ("en", 21, "Resend your last message in about a minute.", "human review"),
        ("pt", None, "Reenvie sua última mensagem mais tarde.", "revisão humana"),
    ],
)
async def test_shared_provider_quota_gives_a_localized_next_step(language, wait, try_again, human):
    error = RateLimitedError("upstream private diagnostics", retry_after_s=wait)
    outcome = await IntakeAgent(FakeChatModel([error, error])).respond(
        said(TicketDraft(), "NG345539"), language=language
    )
    assert try_again in outcome.reply and human in outcome.reply
    assert "private diagnostics" not in outcome.reply
    assert outcome.model_busy and outcome.draft.order_number is None


async def test_rate_limited_call_is_retried_after_the_wait_the_server_asked_for():
    model = FakeChatModel(
        [
            RateLimitedError("Rate limit reached (TPM)", retry_after_s=0.2),
            ModelResponse(text="Thanks! What went wrong?"),
        ]
    )
    agent = IntakeAgent(model, retry_delay_s=0.0, max_retry_wait_s=10.0)

    started = time.perf_counter()
    outcome = await agent.respond(said(TicketDraft(order_number="NG-123456"), "hello"))

    assert time.perf_counter() - started >= 0.2  # waited what was asked, not retry_delay_s
    assert outcome.reply == "Thanks! What went wrong?"
    assert not outcome.model_failed
    assert [p.kind for p in outcome.problems] == ["rate_limited"]


async def test_rate_limited_call_asking_for_a_longer_wait_than_allowed_is_not_retried():
    """The customer is waiting: a 60 s wait is worse than an apology now."""
    model = FakeChatModel(
        [
            RateLimitedError("Rate limit reached (RPD)", retry_after_s=60.0),
            ModelResponse(text="never asked for"),
        ]
    )

    outcome = await IntakeAgent(model, max_retry_wait_s=10.0).respond(
        said(TicketDraft(), "my order is NG-123456")
    )

    assert len(model.requests) == 1
    assert "Resend your last message in about a minute." in outcome.reply
    assert outcome.model_busy and not outcome.model_failed  # a quota, not an outage
    [problem] = outcome.problems
    assert problem.kind == "rate_limited"
    assert "not retried" in problem.message and "60 s" in problem.message


def turn(index, role, text):
    return Turn(index=index, role=role, text=text, at=datetime(2026, 12, 5, 10, 0, tzinfo=UTC))


async def test_model_sees_system_prompt_first_then_history_then_state_brief_then_the_message():
    history = [
        turn(0, "agent", "Hi, what's your order number?"),
        turn(1, "customer", "NG-12"),
        turn(2, "agent", "That needs 6 digits."),
    ]
    events = [
        FieldEvent(
            turn=1,
            field="order_number",
            proposed="NG-12",
            accepted=False,
            reason_code="wrong_length",
        )
    ]
    model = FakeChatModel([ModelResponse(text="Thanks!")])

    await IntakeAgent(model).respond(
        said(TicketDraft(), "NG-123456"), history=history, field_events=events
    )

    request = model.requests[0]
    assert [(m.role, m.content) for m in request[:4]] == [
        ("system", SYSTEM_PROMPT),
        ("assistant", "Hi, what's your order number?"),
        ("user", "NG-12"),
        ("assistant", "That needs 6 digits."),
    ]
    brief, message = request[4:6]
    assert brief.role == "system" and brief.content == render_state_brief(IntakeState(), events)
    assert (message.role, message.content) == ("user", "NG-123456")


async def test_reply_that_repeats_the_state_brief_is_never_shown_to_the_customer():
    brief = render_state_brief(IntakeState(), [])
    model = FakeChatModel([ModelResponse(text=brief)])

    outcome = await IntakeAgent(model).respond(
        said(TicketDraft(), "Hi, I have a problem with an order")
    )

    assert "ticket_state" not in outcome.reply
    assert "order number" in outcome.reply  # fallback built from state asks for the next field
    assert [p.kind for p in outcome.problems] == ["leaked_state_brief"]


async def test_text_only_answer_while_fields_are_missing_gets_one_nudge_to_call_the_tool():
    """Small models sometimes 'note' a value in prose without calling update_ticket."""
    draft = TicketDraft(order_number="NG-123456", description="Boots are the wrong size")
    model = FakeChatModel(
        [
            ModelResponse(text="The urgency is set to medium."),  # claimed, never saved
            update_ticket(urgency="medium"),
            ModelResponse(text="Thanks, noted as medium."),
        ]
    )

    outcome = await IntakeAgent(model).respond(said(draft, "Medium"))

    assert outcome.draft.urgency == "medium"
    assert outcome.reply == "Thanks, noted as medium."
    nudge = model.requests[1][-1]
    assert nudge.role == "system" and "update_ticket" in nudge.content
    assert [p.kind for p in outcome.problems] == ["missing_tool_call"]


async def test_prose_again_after_the_nudge_keeps_the_first_answer_and_records_no_problem():
    """Asked to 'send the reply again', qwen3 sometimes echoes the customer's message instead."""
    model = FakeChatModel(
        [ModelResponse(text="Could you describe the issue?"), ModelResponse(text="I need help")]
    )

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "I need help"))

    assert len(model.requests) == 2
    assert outcome.reply == "Could you describe the issue?"
    assert outcome.problems == []


async def test_no_nudge_when_every_required_field_is_already_accepted():
    draft = TicketDraft(
        order_number="NG-123456",
        description="Pole snapped",
        category="damaged_item",
        urgency="high",
    )
    model = FakeChatModel([ModelResponse(text="Thanks, that's everything.")])

    outcome = await IntakeAgent(model).respond(said(draft, "Thanks"))

    assert len(model.requests) == 1
    assert outcome.reply == "Thanks, that's everything."


FULL_DRAFT = TicketDraft(
    order_number="NG-123456",
    description="The tent pole snapped on first use",
    category="damaged_item",
    urgency="high",
)


def read_back_then(text):
    """The ticket was read back last turn; now the customer says `text`."""
    state = IntakeState(draft=FULL_DRAFT, phase=Phase.CONFIRMING).read_back_given()
    return state.begin_turn(text)


def tool_call(name, **arguments):
    return ModelResponse(tool_calls=[ToolCall(name=name, arguments=arguments)])


async def test_submit_ticket_after_a_clear_yes_closes_complete_without_another_model_call():
    model = FakeChatModel(
        [tool_call("submit_ticket"), ModelResponse(text="Your ticket is created!")]
    )

    outcome = await IntakeAgent(model).respond(read_back_then("Yes, that's right"))

    assert outcome.state.close_reason == "confirmed"
    assert len(model.requests) == 1  # the closing line is code's, not the model's
    assert outcome.problems == []


async def test_a_correction_acknowledged_in_prose_while_confirming_gets_one_nudge():
    """Measured on qwen3:8b (TASK-019): to "Actually, the urgency is low, not high." after the
    read-back it replied "I've changed it to low" without update_ticket (0/8 replays); with the
    tool nudge it saved the value 8/8. README improvement 1."""
    model = FakeChatModel(
        [
            ModelResponse(text="I've changed the urgency to low. Is that all correct?"),
            update_ticket(urgency="low"),
        ]
    )

    outcome = await IntakeAgent(model).respond(read_back_then("Actually, the urgency is low."))

    assert outcome.draft.urgency == "low"
    assert model.requests[1][-1].content == TOOL_NUDGE
    assert outcome.reply == ""  # code reads the changed ticket back
    assert outcome.state.needs_read_back


async def test_a_non_answer_while_confirming_keeps_the_first_reply_after_the_nudge():
    reply = "No problem. Is the ticket correct?"
    model = FakeChatModel([ModelResponse(text=reply), ModelResponse(text=reply)])

    outcome = await IntakeAgent(model).respond(read_back_then("Hmm, let me think."))

    assert len(model.requests) == 2
    assert outcome.reply == reply
    assert outcome.draft == FULL_DRAFT


async def test_tool_calls_after_a_successful_submit_in_the_same_response_are_ignored():
    calls = [
        ToolCall(name="submit_ticket", arguments={}),
        ToolCall(name="update_ticket", arguments={"urgency": "low"}),
    ]
    model = FakeChatModel([ModelResponse(tool_calls=calls)])

    outcome = await IntakeAgent(model).respond(read_back_then("yes"))

    assert outcome.state.closed
    assert outcome.draft.urgency == "high"  # the submitted ticket is not changed afterwards
    assert outcome.field_results == []


@pytest.mark.parametrize(
    ("state", "reason_code"),
    [
        (said(TicketDraft(order_number="NG-123456"), "yes"), "fields_missing"),
        (said(FULL_DRAFT, "yes"), "not_read_back"),  # e.g. a bad email kept it collecting
        (read_back_then("No, wait"), "no_clear_yes"),
    ],
    ids=["too-early", "not-read-back", "no-clear-yes"],
)
async def test_refused_submit_goes_back_to_the_model_with_a_reason_and_is_recorded(
    state, reason_code
):
    model = FakeChatModel([tool_call("submit_ticket"), ModelResponse(text="What should I change?")])

    outcome = await IntakeAgent(model).respond(state)

    assert not outcome.state.closed
    result = last_tool_result(model)
    assert result["submitted"] is False and result["reason_code"] == reason_code
    assert result["next_step"]
    assert outcome.reply == "What should I change?"
    assert [p.kind for p in outcome.problems] == ["submit_refused"]
    assert reason_code in outcome.problems[0].message


async def test_submit_ticket_with_arguments_is_refused_as_a_malformed_call():
    model = FakeChatModel(
        [tool_call("submit_ticket", urgency="low"), ModelResponse(text="Shall I submit it?")]
    )

    outcome = await IntakeAgent(model).respond(read_back_then("yes"))

    assert not outcome.state.closed
    assert "takes no arguments" in last_tool_result(model)["error"]
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        ("customer_left", "abandoned"),
        ("cannot_provide", "incomplete"),
    ],
)
async def test_end_conversation_closes_with_the_given_reason(reason, status):
    model = FakeChatModel([tool_call("end_conversation", reason=reason)])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "I have to go"))

    assert (outcome.state.close_reason, outcome.state.status) == (reason, status)
    assert len(model.requests) == 1
    assert outcome.problems == []


@pytest.mark.parametrize(
    "arguments", [{}, {"reason": "bored"}, {"reason": "customer_left", "x": 1}]
)
async def test_end_conversation_with_a_missing_or_unknown_reason_is_a_malformed_call(arguments):
    model = FakeChatModel([tool_call("end_conversation", **arguments), ModelResponse(text="Ok?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "meh"))

    assert not outcome.state.closed
    error = last_tool_result(model)["error"]
    assert all(reason in error for reason in ["customer_left", "cannot_provide", "out_of_scope"])
    assert [p.kind for p in outcome.problems] == ["malformed_tool_call"]


async def test_cannot_provide_with_every_field_valid_is_refused_and_recorded():
    model = FakeChatModel(
        [tool_call("end_conversation", reason="cannot_provide"), ModelResponse(text="Is it ok?")]
    )

    outcome = await IntakeAgent(model).respond(read_back_then("hmm"))

    assert not outcome.state.closed
    result = last_tool_result(model)
    assert result["ended"] is False and result["reason_code"] == "nothing_missing"
    assert [p.kind for p in outcome.problems] == ["end_refused"]


async def test_update_that_completes_the_ticket_ends_the_turn_for_the_read_back():
    draft = FULL_DRAFT.model_copy(update={"urgency": None})
    model = FakeChatModel([update_ticket(urgency="asap"), ModelResponse(text="Ticket created!")])

    outcome = await IntakeAgent(model).respond(said(draft, "asap"))

    assert outcome.state.needs_read_back
    assert len(model.requests) == 1  # no model reply: code reads the ticket back


async def test_raw_enum_values_and_field_names_in_a_reply_are_said_in_customer_words():
    reply = ModelResponse(text="Noted damaged_item, return_refund? What's your order_number?")
    model = FakeChatModel([reply, reply])  # the second answer follows the one-time tool nudge

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "it broke"))

    assert outcome.reply == "Noted a damaged item, a return or refund? What's your order number?"


@pytest.mark.parametrize(
    ("state", "claim", "asks"),
    [
        (said(TicketDraft(), "hi"), "Your ticket has been created.", "order number"),
        (read_back_then("what now?"), "I've submitted your ticket, all done!", "yes"),
        (read_back_then("ok?"), "Your request is now logged.", "yes"),
    ],
)
async def test_a_reply_claiming_the_ticket_is_submitted_before_it_is_gets_replaced(
    state, claim, asks
):
    model = FakeChatModel([ModelResponse(text=claim), ModelResponse(text=claim)])

    outcome = await IntakeAgent(model).respond(state)

    assert claim not in outcome.reply and asks in outcome.reply.lower()
    assert [p.kind for p in outcome.problems] == ["premature_submit_claim"]


@pytest.mark.parametrize(
    "reply",
    ["Once you confirm, your ticket will be created.", "Shall I submit your ticket?"],
)
async def test_talking_about_submitting_later_is_not_a_claim(reply):
    model = FakeChatModel([ModelResponse(text=reply)])

    outcome = await IntakeAgent(model).respond(read_back_then("what happens next?"))

    assert outcome.reply == reply


async def test_plain_words_that_are_also_field_names_are_left_alone():
    reply = ModelResponse(text="What category is it, and how urgent? Any description helps.")
    model = FakeChatModel([reply, reply])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "it broke"))

    assert outcome.reply == reply.text


async def test_a_reply_imitating_the_read_back_is_replaced_by_the_real_one():
    # Seen in the TASK-010 evals: asked "Medium, I guess." after a read-back with high urgency,
    # qwen3:8b wrote its own read-back saying "medium" without calling update_ticket; the
    # customer's yes then confirmed a ticket stored with high urgency.
    fake = (
        'Let me read your ticket back. Order NG-123456. What happened: "The tent pole snapped '
        "on first use\". I've put it down as a damaged item, with medium urgency. Is that all "
        "correct? Say yes and I'll submit it, or tell me what to change."
    )
    model = FakeChatModel([ModelResponse(text=fake)])

    outcome = await IntakeAgent(model).respond(read_back_then("Medium, I guess."))

    assert outcome.reply == read_back(FULL_DRAFT)  # what the ticket really holds: high urgency
    assert "high urgency" in outcome.reply
    assert [p.kind for p in outcome.problems] == ["imitated_read_back"]


async def test_an_imitated_read_back_while_fields_are_missing_asks_for_the_next_one_instead():
    fake = "Let me read your ticket back. Order NG-123456, a damaged item. Is that correct?"
    model = FakeChatModel([ModelResponse(text=fake), ModelResponse(text=fake)])  # nudge, again

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hello"))

    assert "read your ticket back" not in outcome.reply
    assert "order number" in outcome.reply
    assert [p.kind for p in outcome.problems][-1] == "imitated_read_back"


# --- replies in the conversation language (PRD 003) ----------------------------------------------


async def test_model_is_told_the_reply_language_in_the_state_brief():
    model = FakeChatModel([ModelResponse(text="¿Cuál es su número de pedido?")])

    await IntakeAgent(model).respond(said(TicketDraft(), "Hola, tengo un problema"), language="es")

    brief = model.requests[0][-2].content
    assert "Reply language: Spanish" in brief


async def test_fallback_reply_is_in_the_conversation_language():
    model = FakeChatModel([ModelResponse(text="")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hola"), language="pt")

    assert outcome.reply == "Desculpe, não entendi bem. Pode me dizer o número do seu pedido?"


async def test_fallback_reply_repeats_the_rejection_hint_in_the_conversation_language():
    model = FakeChatModel([update_ticket(order_number="NG-12"), ModelResponse(text="")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "NG-12"), language="es")

    assert outcome.reply.startswith("Perdone, no lo entendí bien. ¿Me puede decir su número")
    assert outcome.reply.endswith("NG- seguido de 6 dígitos, por ejemplo NG-123456.")


@pytest.mark.parametrize(
    ("failure", "reply"),
    [
        (ChatModelTimeoutError("slow"), "Lo siento, tuve un problema técnico"),
        (RateLimitedError("busy", retry_after_s=0.0), "La IA de la demo ha alcanzado"),
    ],
)
async def test_model_down_apologies_are_in_the_conversation_language(failure, reply):
    model = FakeChatModel([failure, failure])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "hola"), language="es")

    assert outcome.reply.startswith(reply)


async def test_raw_enum_values_in_a_spanish_reply_become_spanish_words():
    model = FakeChatModel([ModelResponse(text="¿Es un damaged_item?")])

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "se rompió"), language="es")

    assert outcome.reply == "¿Es un un artículo dañado?"


async def test_an_imitated_read_back_in_portuguese_is_replaced_by_the_real_one_in_portuguese():
    draft = TicketDraft(
        order_number="NG-123456", description="Barraca rasgada", category="damaged_item",
        urgency="high",
    )  # fmt: skip
    model = FakeChatModel([ModelResponse(text="Vou ler o seu ticket: urgência média.")])

    outcome = await IntakeAgent(model).respond(said(draft, "tudo certo?"), language="pt")

    assert outcome.reply == read_back(draft, "pt")


BACKUP_ANSWERED = Fallback(
    model_id="groq:openai/gpt-oss-20b", reason="groq:qwen/qwen3.8-27b rate limited: daily cap"
)


async def test_an_answer_from_a_fallback_model_is_noted_once_per_turn():
    """TASK-022: the record must say which model answered; a fallback answer is not a failure."""
    model = FakeChatModel(
        [
            update_ticket(order_number="NG-123456").model_copy(
                update={"fallback": BACKUP_ANSWERED}
            ),
            ModelResponse(text="Got it. What went wrong?", fallback=BACKUP_ANSWERED),
        ]
    )

    outcome = await IntakeAgent(model).respond(said(TicketDraft(), "NG-123456"))

    assert outcome.reply == "Got it. What went wrong?"
    assert not outcome.model_busy and not outcome.model_failed
    assert [(p.kind, p.message) for p in outcome.problems] == [
        (
            "model_fallback",
            "answered by groq:openai/gpt-oss-20b (groq:qwen/qwen3.8-27b rate limited: daily cap)",
        )
    ]


def test_reply_checks_run_in_one_documented_order():
    """TASK-067: the checks on a prose reply are one ordered table, not an if/elif chain. A broken
    reply (cut off, a number for the wrong case) is fixed first; the language is checked last."""
    from intake_agent.agent.intake_agent import CALLS_NEEDED_AFTER_NUDGE, REPLY_CHECKS

    names = [check.name for check in REPLY_CHECKS]
    needed = {check.name: check.calls_needed for check in REPLY_CHECKS}

    assert names == ["cut_off", "wrong_case", "tool_nudge", "urgency", "language"]
    assert needed["tool_nudge"] == CALLS_NEEDED_AFTER_NUDGE
    assert {needed[n] for n in names if n != "tool_nudge"} == {1}
