"""The per-turn state brief: what the model is told about the ticket before each customer turn."""

import pytest

from intake_agent.agent.state_brief import render_state_brief
from intake_agent.domain.fields import FieldName
from intake_agent.domain.intake_state import IntakeState, Phase
from intake_agent.domain.record import FieldEvent
from intake_agent.domain.ticket import TicketDraft


def test_brief_lists_accepted_values_and_the_required_fields_still_missing():
    draft = TicketDraft(order_number="NG-123456", category="damaged_item")

    brief = render_state_brief(IntakeState(draft=draft), field_events=[])

    assert "order_number = NG-123456" in brief
    assert "category = damaged_item" in brief
    assert "Still missing (required): description, urgency" in brief


def rejected(turn, field, proposed, reason_code):
    return FieldEvent(
        turn=turn, field=field, proposed=proposed, accepted=False, reason_code=reason_code
    )


def test_brief_shows_last_turns_rejections_with_hint_and_attempts_left():
    events = [
        rejected(1, "order_number", "NG-12", "wrong_length"),
        rejected(3, "order_number", "12345", "wrong_length"),
        rejected(3, "urgency", "purple", "unknown_value"),
    ]

    state = IntakeState(reasks={FieldName.ORDER_NUMBER: 2})  # the cap the state enforces

    brief = render_state_brief(state, field_events=events)

    assert '"NG-12"' not in brief  # an older turn's rejection is history, not news
    assert 'order_number "12345" (wrong_length)' in brief
    assert "NG- followed by 6 digits" in brief  # the field's hint
    assert "attempts left: 1" in brief  # 3 per field, 2 turns without a valid order number
    assert 'urgency "purple" (unknown_value)' in brief
    assert "attempts left: 3" in brief


def test_brief_has_no_rejection_line_when_the_last_turn_was_accepted():
    events = [rejected(1, "order_number", "NG-12", "wrong_length")]
    accepted = FieldEvent(turn=3, field="order_number", proposed="NG-123456", accepted=True)

    brief = render_state_brief(
        IntakeState(draft=TicketDraft(order_number="NG-123456")), [*events, accepted]
    )

    assert "Rejected" not in brief


def test_brief_ends_with_the_next_step_naming_the_first_missing_field():
    brief = render_state_brief(
        IntakeState(draft=TicketDraft(order_number="NG-123456")), field_events=[]
    )

    last_line = brief.splitlines()[-2]
    assert last_line.startswith("- Next step:")
    assert "update_ticket" in last_line
    assert "description" in last_line and "Could you tell me what went wrong?" in last_line
    assert "never fill" in last_line


def test_brief_next_step_when_nothing_required_is_missing_does_not_ask_for_more():
    draft = TicketDraft(
        order_number="NG-123456",
        description="Pole snapped",
        category="damaged_item",
        urgency="high",
    )

    last_line = render_state_brief(IntakeState(draft=draft), field_events=[]).splitlines()[-2]

    assert last_line.startswith("- Next step:") and "all required fields are accepted" in last_line


def test_brief_is_a_tagged_note_the_model_must_not_repeat():
    lines = render_state_brief(IntakeState(), field_events=[]).splitlines()

    assert lines[0] == "<ticket_state>" and lines[-1] == "</ticket_state>"
    assert "never repeat" in lines[1]


def full_draft():
    return TicketDraft(
        order_number="NG-123456",
        description="Pole snapped",
        category="damaged_item",
        urgency="high",
    )


def test_brief_names_the_phase():
    collecting = render_state_brief(IntakeState(), field_events=[])
    confirming = render_state_brief(
        IntakeState(draft=full_draft(), phase=Phase.CONFIRMING).read_back_given(), field_events=[]
    )

    assert "- Phase: collecting" in collecting
    assert "- Phase: confirming" in confirming


def test_brief_while_confirming_allows_submit_only_after_a_clear_yes():
    state = IntakeState(draft=full_draft(), phase=Phase.CONFIRMING).read_back_given()

    last_line = render_state_brief(state, field_events=[]).splitlines()[-2]

    assert last_line.startswith("- Next step:")
    assert "read back" in last_line
    assert "clear yes" in last_line and "submit_ticket" in last_line
    assert "update_ticket" in last_line  # a correction
    assert "a damaged item" in last_line and "high urgency" in last_line  # customer words
    # PRD 004: a question instead of a yes is looked up, not taken as a confirmation
    assert "question" in last_line and "search_knowledge_base" in last_line


def test_brief_says_when_attempts_are_running_out_and_how_to_end():
    state = IntakeState(reasks={FieldName.ORDER_NUMBER: 2})

    brief = render_state_brief(state, field_events=[])

    assert "order_number: 1 attempt left" in brief
    assert "end_conversation" in brief and "cannot_provide" in brief


def test_brief_next_step_after_a_re_ask_helps_instead_of_repeating_the_question():
    state = IntakeState(reasks={FieldName.ORDER_NUMBER: 1})

    last_line = render_state_brief(state, field_events=[]).splitlines()[-2]

    assert "Could you tell me your order number?" not in last_line
    assert "not word for word" in last_line
    assert "end_conversation" in last_line and "never say goodbye without" in last_line


def test_brief_names_the_reply_language_just_before_the_next_step():
    lines = render_state_brief(IntakeState(), field_events=[], language="es").splitlines()

    assert lines[-3].startswith("- Reply language: Spanish")
    assert "description" in lines[-3]  # kept in the customer's own words, never translated
    # Measured: "keep the enum values exactly as given" made the model hold back a Spanish category
    # ("un artículo dañado"). TASK-052: the line asks for the allowed value, mapped by the model,
    # and says the customer's words are accepted too, so nothing is held back.
    assert "allowed value" in lines[-3] and "customer's words are accepted" in lines[-3]
    assert "enum" not in lines[-3]


@pytest.mark.parametrize(("language", "address"), [("es", "usted"), ("pt", "você")])
def test_the_reply_language_line_names_the_form_of_address_the_fixed_lines_use(language, address):
    """TASK-050: the model wrote "¿Lo consideras…?" (tú) between code lines that say "Diga sí"."""
    brief = render_state_brief(IntakeState(), field_events=[], language=language)

    assert f"address the customer as {address}" in brief


def test_an_english_brief_has_no_reply_language_line():
    # Measured: the extra line cost the English scenarios (several_fields_first_turn 1/3 vs 3/3),
    # so English keeps the brief the PRD scenarios were tuned on.
    assert "Reply language" not in render_state_brief(IntakeState(), field_events=[])


def test_brief_next_step_suggests_the_question_in_the_reply_language():
    state = IntakeState(draft=TicketDraft(order_number="NG-123456"))

    last_line = render_state_brief(state, field_events=[], language="pt").splitlines()[-2]

    assert "Pode me contar o que deu errado?" in last_line


def test_brief_while_confirming_in_spanish_quotes_the_read_back_words():
    state = IntakeState(draft=full_draft(), phase=Phase.CONFIRMING).read_back_given()

    last_line = render_state_brief(state, field_events=[], language="es").splitlines()[-2]

    assert "un artículo dañado" in last_line and "urgencia alta" in last_line


DESCRIPTION_HINT = "pass that as description too"


def test_brief_while_description_is_missing_says_to_pass_what_went_wrong_as_description():
    """Measured on qwen3:8b (TASK-019): from "My hiking boots came in the wrong size, so it's a
    wrong item. Medium urgency." it saved category and urgency but not the description (1/20 with
    the search tool offered). "...that is the description" fixed that but then swallowed the order
    number of "My order NG-907316 still hasn't arrived" into the description (0/6); "...pass that
    as description too ... next to the other values" got both right (24/24 over four turns)."""
    asked_order = IntakeState(reasks={FieldName.ORDER_NUMBER: 1})
    asked_description = IntakeState(draft=TicketDraft(order_number="NG-123456"))

    for state in (asked_order, asked_description):
        last_line = render_state_brief(state, field_events=[]).splitlines()[-2]
        assert DESCRIPTION_HINT in last_line
        assert "customer's own words" in last_line and "next to the other values" in last_line


def test_brief_has_no_description_hint_once_the_description_is_accepted():
    draft = TicketDraft(order_number="NG-123456", description="The tent pole snapped")

    last_line = render_state_brief(IntakeState(draft=draft), field_events=[]).splitlines()[-2]

    assert DESCRIPTION_HINT not in last_line


def test_a_spanish_brief_asks_for_knowledge_searches_in_english():
    """Measured on qwen3:8b: a Spanish customer's "¿cuánto tarda un reembolso?" was searched as
    "cuánto tarda un reembolso", which the English articles can't match (BM25 is lexical), so the
    answer was "no tengo esa información". English briefs stay as measured."""
    line = render_state_brief(IntakeState(), field_events=[], language="es").splitlines()[-3]

    assert "search_knowledge_base" in line and "in English" in line
    assert "search_knowledge_base" not in "\n".join(
        render_state_brief(IntakeState(), field_events=[]).splitlines()[:-2]
    )


def recalled(same_issue=None, email_matched=True):
    from datetime import UTC, datetime

    from intake_agent.domain.memory import MemoryEntry
    from intake_agent.domain.record import Recall

    contact = MemoryEntry(
        conversation_id="c-1",
        closed_at=datetime(2026, 12, 5, 17, 30, tzinfo=UTC),
        status="complete",
        close_reason="confirmed",
        ticket_id="TKT-2H5MV2",
        category="damaged_item",
        urgency="high",
        issue="The tent pole snapped",
        email_matched=email_matched,
    )
    return Recall(contacts=[contact], asked_turn=4, same_issue=same_issue)


def test_a_recalled_earlier_contact_is_in_the_brief_with_its_ticket_and_issue():
    brief = render_state_brief(IntakeState(), field_events=[], recall=recalled())

    line = next(text for text in brief.splitlines() if text.startswith("- Previous contact"))
    for fact in ("2026-12-05", "TKT-2H5MV2", "damaged_item", "high", "complete", "tent pole"):
        assert fact in line
    assert "not values for this ticket" in brief


def test_the_customers_answer_about_the_same_issue_is_in_the_brief():
    same = render_state_brief(IntakeState(), field_events=[], recall=recalled(same_issue=True))
    new = render_state_brief(IntakeState(), field_events=[], recall=recalled(same_issue=False))

    assert "said this is the same issue" in same
    assert "said this is a new issue" in new


def test_without_a_recall_the_brief_is_unchanged():
    state = IntakeState(draft=TicketDraft(order_number="NG-123456"))

    with_none = render_state_brief(state, field_events=[], recall=None)

    assert with_none == render_state_brief(state, field_events=[])
    assert "Previous contact" not in with_none


def test_an_unmatched_contacts_issue_stays_out_of_the_brief_so_the_model_cannot_repeat_it():
    brief = render_state_brief(IntakeState(), field_events=[], recall=recalled(email_matched=False))

    line = next(text for text in brief.splitlines() if text.startswith("- Previous contact"))
    assert "TKT-2H5MV2" in line and "tent pole" not in line
