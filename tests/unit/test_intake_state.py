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
from intake_agent.domain.ticket import ProposedValues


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


def test_all_required_fields_valid_moves_to_confirming_and_a_read_back_is_due():
    state, _ = IntakeState().begin_turn("...").update(propose(**FULL))

    assert state.phase is Phase.CONFIRMING
    assert state.needs_read_back


def test_submit_with_required_fields_missing_is_refused_with_a_reason():
    state, _ = IntakeState().begin_turn("yes").update(propose(order_number="NG-123456"))

    with pytest.raises(SubmitRefusedError) as refused:
        state.submit()

    assert refused.value.reason_code is Refusal.FIELDS_MISSING
    assert not state.closed


def complete_state(utterance="..."):
    state, _ = IntakeState().begin_turn(utterance).update(propose(**FULL))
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

    gave_description, _ = state.begin_turn("the pole snapped").update(
        propose(description="The tent pole snapped on first use")
    )
    state = gave_description.end_turn(call_cap_hit=False)

    assert not state.closed
    assert state.attempts_left(FieldName.ORDER_NUMBER) == 1


def test_the_total_turn_cap_closes_incomplete_even_while_waiting_for_confirmation():
    state = IntakeState(caps=Caps(max_customer_turns=2)).begin_turn("...")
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
