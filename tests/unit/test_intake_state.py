"""Intake state: the conversation lifecycle (docs/architecture.md § 4) as pure transitions."""

import pytest

from intake_agent.domain.fields import FieldName
from intake_agent.domain.intake_state import (
    Caps,
    CloseReason,
    ConversationStatus,
    EndReason,
    EndRefusedError,
    IntakeState,
    Phase,
    Refusal,
    SubmitRefusedError,
    TransitionRefusedError,
)
from intake_agent.domain.ticket import ProposedValues, TicketDraft


def test_a_new_conversation_starts_collecting_with_every_required_field_missing():
    state = IntakeState()

    assert state.phase is Phase.COLLECTING
    assert state.missing == ["order_number", "description", "category", "urgency"]
    assert not state.closed


def propose(**values):
    return ProposedValues(**values)


def test_accepted_and_rejected_values_keep_collecting_while_fields_are_missing():
    state, results = (
        IntakeState()
        .begin_turn("NG 123456, urgency purple")
        .update(propose(order_number="NG 123456", urgency="purple"))
    )

    assert state.phase is Phase.COLLECTING
    assert state.draft.order_number == "NG-123456"
    assert state.draft.urgency is None
    assert [(r.field, r.accepted) for r in results] == [
        ("order_number", True),
        ("urgency", False),
    ]


FULL = {
    "order_number": "NG-123456",
    "description": "The tent pole snapped on first use",
    "category": "broken",
    "urgency": "asap",
}


SAID = "Order NG-123456: the tent pole snapped on first use, it's broken, asap"


def test_all_required_fields_valid_moves_to_confirming_and_a_read_back_is_due():
    state, _ = IntakeState().begin_turn(SAID).update(propose(**FULL))

    assert state.phase is Phase.CONFIRMING
    assert state.needs_read_back


def test_submit_with_required_fields_missing_is_refused_with_a_reason():
    state, _ = IntakeState().begin_turn("NG-123456").update(propose(order_number="NG-123456"))

    with pytest.raises(SubmitRefusedError) as refused:
        state.submit()

    assert refused.value.reason_code is Refusal.FIELDS_MISSING
    assert not state.closed


def complete_state(utterance=SAID):
    """All required fields accepted in the turn where the customer said `utterance` (after
    giving them in an earlier message, when it isn't SAID)."""
    earlier = IntakeState() if utterance == SAID else IntakeState().begin_turn(SAID)
    state, _ = earlier.begin_turn(utterance).update(propose(**FULL))
    return state


def test_submit_before_the_ticket_was_read_back_is_refused():
    with pytest.raises(SubmitRefusedError) as refused:
        complete_state(utterance="yes").submit()

    assert refused.value.reason_code is Refusal.NOT_READ_BACK


def read_back_state():
    return complete_state().read_back_given()


def test_a_clear_yes_after_the_read_back_submits_and_closes_complete():
    state = read_back_state()
    assert not state.needs_read_back

    closed = state.begin_turn("Yes, that's right").submit()

    assert closed.closed
    assert closed.close_reason is CloseReason.CONFIRMED
    assert closed.status is ConversationStatus.COMPLETE


def test_submit_after_the_read_back_without_a_clear_yes_is_refused():
    with pytest.raises(SubmitRefusedError) as refused:
        read_back_state().begin_turn("No, wait").submit()

    assert refused.value.reason_code is Refusal.NO_CLEAR_YES


@pytest.mark.parametrize(
    ("state", "reason", "status"),
    [
        (IntakeState(), EndReason.CUSTOMER_LEFT, ConversationStatus.ABANDONED),
        (read_back_state(), EndReason.CUSTOMER_LEFT, ConversationStatus.ABANDONED),
        (IntakeState(), EndReason.CANNOT_PROVIDE, ConversationStatus.INCOMPLETE),
        (IntakeState(), EndReason.OUT_OF_SCOPE, ConversationStatus.INCOMPLETE),
    ],
    ids=["collecting-left", "confirming-left", "cannot-provide", "out-of-scope"],
)
def test_ending_the_conversation_closes_it_with_the_matching_status(state, reason, status):
    closed = state.end(reason)

    assert closed.closed
    assert closed.close_reason == reason
    assert closed.status is status


def test_cannot_provide_when_nothing_required_is_missing_is_refused():
    with pytest.raises(EndRefusedError) as refused:
        read_back_state().end(EndReason.CANNOT_PROVIDE)

    assert refused.value.reason_code == "nothing_missing"


def test_a_valid_correction_after_the_read_back_needs_a_new_read_back_before_submit():
    corrected, _ = (
        read_back_state()
        .begin_turn("yes, but actually it's NG-654321")
        .update(propose(order_number="NG-654321"))
    )

    assert corrected.draft.order_number == "NG-654321"
    assert corrected.needs_read_back
    with pytest.raises(SubmitRefusedError) as refused:
        corrected.submit()
    assert refused.value.reason_code is Refusal.CHANGED_SINCE_READ_BACK


def test_a_rejected_correction_goes_back_to_collecting_and_voids_the_read_back():
    disputed, results = (
        read_back_state().begin_turn("no, it's NG-65432").update(propose(order_number="NG-65432"))
    )

    assert [r.accepted for r in results] == [False]
    assert disputed.phase is Phase.COLLECTING
    assert disputed.draft.order_number == "NG-123456"  # latest valid value stays
    with pytest.raises(SubmitRefusedError) as refused:
        disputed.begin_turn("yes").submit()
    assert refused.value.reason_code is Refusal.NOT_READ_BACK


def test_a_complete_ticket_moves_to_confirming_once_a_turn_rejects_nothing():
    bad_email, _ = complete_state().update(propose(contact_email="ana@"))
    assert bad_email.end_turn(call_cap_hit=False).phase is Phase.COLLECTING

    skipped = bad_email.end_turn(call_cap_hit=False).begin_turn("skip the email")

    assert skipped.end_turn(call_cap_hit=False).needs_read_back


def unproductive_turn(state, said="I don't know it"):
    return state.begin_turn(said).end_turn(call_cap_hit=False)


def test_three_turns_without_a_valid_order_number_close_incomplete_on_the_re_ask_cap():
    state = IntakeState()
    for _ in range(2):
        state = unproductive_turn(state)
        assert not state.closed
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 1

    state = unproductive_turn(state)

    assert state.closed
    assert state.close_reason is CloseReason.REASK_CAP
    assert state.status is ConversationStatus.INCOMPLETE
    assert state.missing == ["order_number", "description", "category", "urgency"]


def test_a_turn_that_fills_another_field_does_not_count_as_a_re_ask():
    state = unproductive_turn(unproductive_turn(IntakeState()))

    gave_description, _ = state.begin_turn("The tent pole snapped on first use").update(
        propose(description="The tent pole snapped on first use")
    )
    state = gave_description.end_turn(call_cap_hit=False)

    assert not state.closed
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 1


def test_the_total_turn_cap_closes_incomplete_even_while_waiting_for_confirmation():
    state = IntakeState(caps=Caps(max_customer_turns=2)).begin_turn(SAID)
    state, _ = state.update(propose(**FULL))
    state = state.end_turn(call_cap_hit=False).read_back_given()
    assert not state.closed

    state = state.begin_turn("what happens next?").end_turn(call_cap_hit=False)

    assert state.close_reason is CloseReason.TURN_CAP
    assert state.status is ConversationStatus.INCOMPLETE


def test_hitting_the_per_turn_llm_call_cap_on_consecutive_turns_closes_incomplete():
    state = read_back_state()
    for call_cap_hit in [True, False, True]:  # a normal turn in between resets the count
        state = state.begin_turn("...").end_turn(call_cap_hit=call_cap_hit)
        assert not state.closed

    state = state.begin_turn("...").end_turn(call_cap_hit=True)

    assert state.close_reason is CloseReason.LLM_CALL_CAP
    assert state.status is ConversationStatus.INCOMPLETE


def test_a_closed_conversation_refuses_further_changes():
    closed = read_back_state().begin_turn("yes").submit()

    with pytest.raises(TransitionRefusedError) as refused:
        closed.update(propose(urgency="low"))

    assert refused.value.reason_code is Refusal.ALREADY_CLOSED


def failed_model_turn(state, said="NG-123456"):
    return state.begin_turn(said).end_turn(call_cap_hit=False, model_failed=True)


def test_three_turns_in_a_row_without_a_working_model_close_failed():
    state = IntakeState()
    for _ in range(2):
        state = failed_model_turn(state)
        assert not state.closed

    state = failed_model_turn(state)

    assert state.phase is Phase.CLOSED
    assert state.close_reason is CloseReason.MODEL_FAILURE
    assert state.status is ConversationStatus.FAILED


def test_a_turn_the_model_failed_on_is_not_the_customers_re_ask_and_a_working_turn_resets_it():
    state = failed_model_turn(failed_model_turn(IntakeState()))
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 3  # the customer did nothing wrong

    state = unproductive_turn(state)  # the model answered again
    state = failed_model_turn(failed_model_turn(state))

    assert not state.closed
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 2


def test_an_order_number_the_customer_never_said_is_rejected_and_never_stored():
    state, [result] = (
        IntakeState()
        .begin_turn("my tent arrived broken")
        .update(propose(order_number="NG-123456"))  # invented by the model
    )

    assert state.draft.order_number is None
    assert (result.accepted, result.reason_code) == (False, "not_from_customer")
    assert result.hint is not None and "order number" in result.hint


@pytest.mark.parametrize(
    "said",
    [
        ["it's n g four five six one two three"],  # spoken, as the voice channel hears it
        ["NG 456-123", "the zipper broke"],  # typed loosely, in an earlier message
        ["ng four five 6 one 2 three"],
    ],
)
def test_an_order_number_the_customer_said_in_any_form_is_accepted(said):
    state = IntakeState()
    for message in said:
        state = state.begin_turn(message)

    state, [result] = state.update(propose(order_number="NG-456123"))

    assert result.accepted and state.draft.order_number == "NG-456123"


@pytest.mark.parametrize(
    "said", [["I ordered 456 boots and 123 socks"], ["my order is NG 456", "123 of them broke"]]
)
def test_digits_from_separate_numbers_do_not_make_an_order_number(said):
    state = IntakeState()
    for message in said:
        state = state.begin_turn(message)

    _, [result] = state.update(propose(order_number="NG-456123"))

    assert result.reason_code == "not_from_customer"


@pytest.mark.parametrize(
    "said", ["write to Ana.Silva@Example.com", "it's ana dot silva at example dot com"]
)
def test_an_email_the_customer_gave_is_accepted_typed_or_spoken(said):
    state, [result] = (
        IntakeState().begin_turn(said).update(propose(contact_email="ana.silva@example.com"))
    )

    assert result.accepted and state.draft.contact_email == "ana.silva@example.com"


def test_an_email_the_customer_never_gave_is_rejected():
    state, [result] = (
        IntakeState()
        .begin_turn("my name is Ana Silva")
        .update(propose(contact_email="ana.silva@example.com"))
    )

    assert state.draft.contact_email is None
    assert result.reason_code == "not_from_customer"


def test_a_yes_counts_only_when_the_read_back_was_the_last_thing_the_customer_heard():
    # Read-back, then a correction the model only answered in prose (no update_ticket call):
    # the ticket still holds the old values, so a later "great, thanks" must not submit it.
    answered = read_back_state().begin_turn("Actually please make it medium urgency")
    state = answered.end_turn(call_cap_hit=False)

    assert state.needs_read_back  # code reads the unchanged ticket back again
    with pytest.raises(SubmitRefusedError) as refused:
        state.begin_turn("great, thanks").submit()
    assert refused.value.reason_code is Refusal.NOT_READ_BACK


def test_after_a_fresh_read_back_a_clear_yes_submits_again():
    answered = read_back_state().begin_turn("Actually please make it medium urgency")
    state = answered.end_turn(call_cap_hit=False).read_back_given()

    assert not state.needs_read_back
    assert state.begin_turn("yes, that's right").submit().close_reason is CloseReason.CONFIRMED


def test_a_plain_yes_right_after_the_read_back_lets_code_submit_without_the_model():
    assert read_back_state().begin_turn("Yes, correct.").confirmed_by_reply


@pytest.mark.parametrize(
    "said", ["Yes, and my email is ana at mail dot com, please add it", "hmm, not sure"]
)
def test_an_answer_that_is_not_a_plain_yes_is_left_to_the_model(said):
    assert not read_back_state().begin_turn(said).confirmed_by_reply


def test_a_plain_yes_that_does_not_answer_a_read_back_confirms_nothing():
    stale = read_back_state().begin_turn("what happens next?").end_turn(call_cap_hit=False)
    assert not stale.begin_turn("yes").confirmed_by_reply
    assert not complete_state(utterance="yes").confirmed_by_reply  # never read back


def busy_model_turn(state, said="NG-123456"):
    return state.begin_turn(said).end_turn(call_cap_hit=False, model_busy=True)


def test_turns_the_hosted_model_was_rate_limited_on_never_close_failed_or_use_up_re_asks():
    state = failed_model_turn(failed_model_turn(IntakeState()))
    for _ in range(5):  # a busy quota is not an outage: the customer can just send it again
        state = busy_model_turn(state)

    assert not state.closed
    assert state.model_failures == 2  # neither counted nor reset by a rate-limited turn
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 3


def question_turn(state, said="How long do refunds take?"):
    """A turn in which the model answered a knowledge-base question (PRD 004)."""
    return state.begin_turn(said).end_turn(call_cap_hit=False, answered_question=True)


def test_questions_answered_from_the_knowledge_base_do_not_use_up_the_asked_fields_attempts():
    state = IntakeState()
    for _ in range(5):
        state = question_turn(state)

    assert not state.closed
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 3
    assert state.customer_turns == 5  # the turn cap still bounds a conversation of questions


def test_a_question_turn_that_also_had_a_value_refused_still_counts_as_a_re_ask():
    state, _ = (
        IntakeState()
        .begin_turn("NG-12, and how long do refunds take?")
        .update(propose(order_number="NG-12"))
    )

    state = state.end_turn(call_cap_hit=False, answered_question=True)

    assert state.attempts_left(FieldName.ORDER_NUMBER) == 2


def test_answering_codes_same_issue_question_is_not_a_re_ask_even_if_the_answer_was_refused():
    # PRD 005: "No, something new" answers code's question; a model that tried to save it as
    # the description (refused: too short) doesn't make it the customer's failed attempt.
    state, _ = (
        IntakeState(draft=TicketDraft(order_number="NG-123456"))
        .begin_turn("No, it's something new")
        .update(propose(description="something new"))
    )

    state = state.end_turn(call_cap_hit=False, answered_recall=True)

    assert state.attempts_left(FieldName.DESCRIPTION) == 3


@pytest.mark.parametrize("outage", [{"model_busy": True}, {"model_failed": True}])
def test_a_turn_the_model_could_not_answer_keeps_the_read_back_standing(outage):
    # The customer answered the read-back, but the model was rate limited / down: they get the
    # apology (not a repeat of the read-back) and may resend the correction or confirm.
    answered = read_back_state().begin_turn("No, the urgency should be medium.")
    state = answered.end_turn(call_cap_hit=False, **outage)

    assert not state.needs_read_back
    assert state.begin_turn("Yes, correct.").confirmed_by_reply


# --- A longer clear yes at the read-back (TASK-031) ---------------------------------------

LONG_YES = "Yes, that's all correct, thank you so much for the help"


def answered_with(said, **values):
    """The read-back answered with `said`; the model's turn proposed `values`."""
    state = read_back_state().begin_turn(said)
    if values:
        state, _ = state.update(propose(**values))
    return state


def test_a_long_clear_yes_the_model_left_unsubmitted_is_confirmed_by_code():
    state = answered_with(LONG_YES)

    assert not state.confirmed_by_reply  # too long for code to submit before the model
    assert state.confirmed_by_yes
    assert state.submit().close_reason is CloseReason.CONFIRMED


def test_a_yes_that_adds_only_an_optional_value_needs_no_new_read_back():
    state = answered_with("Yes, and my email is dana@example.com", contact_email="dana@example.com")

    assert state.changed_since_read_back == ["contact_email"]
    assert state.confirmed_by_yes
    closed = state.submit()
    assert closed.close_reason is CloseReason.CONFIRMED
    assert closed.draft.contact_email == "dana@example.com"


def test_a_yes_that_changes_a_required_field_still_needs_a_fresh_read_back():
    state = answered_with("Yes, and the urgency is medium", urgency="medium")

    assert state.changed_since_read_back == ["urgency"]
    assert not state.confirmed_by_yes
    assert state.needs_read_back
    with pytest.raises(SubmitRefusedError) as refused:
        state.submit()
    assert refused.value.reason_code is Refusal.CHANGED_SINCE_READ_BACK


def test_a_yes_with_a_refused_value_is_not_confirmed():
    state = answered_with("Yes, and my email is dana at example", contact_email="dana at example")

    assert not state.confirmed_by_yes


@pytest.mark.parametrize("said", ["Yes but the urgency is high", "hmm, not sure", "what next?"])
def test_an_answer_with_doubt_is_never_confirmed_by_code(said):
    assert not answered_with(said).confirmed_by_yes


def test_a_yes_that_does_not_answer_a_read_back_is_never_confirmed_by_code():
    stale = read_back_state().begin_turn("what happens next?").end_turn(call_cap_hit=False)
    assert not stale.begin_turn(LONG_YES).confirmed_by_yes


def test_a_short_yes_that_names_a_value_goes_to_the_model_first():
    # "Yes, the urgency is high" is 5 words: code alone would submit the old urgency.
    assert not read_back_state().begin_turn("Yes, the urgency is high").confirmed_by_reply
    assert not read_back_state().begin_turn("yes, dana@example.com").confirmed_by_reply


@pytest.mark.parametrize(
    ("said", "field", "expected"),
    [
        ("Sí, es una emergencia.", "urgency", "critical"),
        ("Sim, é um item errado.", "category", "wrong_item"),
    ],
)
def test_multilingual_yes_with_a_new_value_requires_fresh_readback(said, field, expected):
    state = read_back_state().begin_turn(said)
    assert not state.confirmed_by_reply
    with pytest.raises(SubmitRefusedError):
        state.submit()
    corrected, _ = state.save_stated_values()
    assert getattr(corrected.draft, field) == expected
    assert corrected.needs_read_back and not corrected.confirmed_by_yes


@pytest.mark.parametrize(
    ("said", "quoted"),
    [
        (  # live demo, 2026-12-08: the hosted model left the order number out of the quote
            "Hola, mi pedido NG-604219 llegó con la tienda de campaña rota, una varilla partida.",
            "mi pedido llegó con la tienda de campaña rota, una varilla partida",
        ),
        (
            "my order NG 482913 arrived with a broken zipper",
            "my order arrived with a broken zipper",
        ),
        ("o pedido NG-123456 chegou com o zíper quebrado", "o pedido chegou com o zíper quebrado"),
    ],
)
def test_a_description_quoted_without_the_order_number_is_still_the_customers_words(said, quoted):
    state, [result] = IntakeState().begin_turn(said).update(propose(description=quoted))

    assert result.accepted and state.draft.description == quoted


@pytest.mark.parametrize(
    "quoted",
    [
        "La tienda de campaña llegó rota, con una varilla partida",  # reworded: still refused
        "mi pedido llegó con la tienda de campaña rota",  # fine: a verbatim part
    ],
)
def test_only_order_number_words_may_be_left_out_of_a_description(quoted):
    said = "Hola, mi pedido NG-604219 llegó con la tienda de campaña rota, una varilla partida."
    _, [result] = IntakeState().begin_turn(said).update(propose(description=quoted))

    assert result.accepted == quoted.startswith("mi pedido")
