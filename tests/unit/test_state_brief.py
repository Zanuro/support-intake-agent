"""The per-turn state brief: what the model is told about the ticket before each customer turn."""

from intake_agent.agent.state_brief import render_state_brief
from intake_agent.domain.record import FieldEvent
from intake_agent.domain.ticket import TicketDraft


def test_brief_lists_accepted_values_and_the_required_fields_still_missing():
    draft = TicketDraft(order_number="NG-123456", category="damaged_item")

    brief = render_state_brief(draft, field_events=[])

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

    brief = render_state_brief(TicketDraft(), field_events=events)

    assert '"NG-12"' not in brief  # an older turn's rejection is history, not news
    assert 'order_number "12345" (wrong_length)' in brief
    assert "NG- followed by 6 digits" in brief  # the field's hint
    assert "attempts left: 1" in brief  # 3 per field, 2 used
    assert 'urgency "purple" (unknown_value)' in brief
    assert "attempts left: 2" in brief


def test_brief_has_no_rejection_line_when_the_last_turn_was_accepted():
    events = [rejected(1, "order_number", "NG-12", "wrong_length")]
    accepted = FieldEvent(turn=3, field="order_number", proposed="NG-123456", accepted=True)

    brief = render_state_brief(TicketDraft(order_number="NG-123456"), [*events, accepted])

    assert "Rejected" not in brief


def test_brief_ends_with_the_next_step_naming_the_first_missing_field():
    brief = render_state_brief(TicketDraft(order_number="NG-123456"), field_events=[])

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

    last_line = render_state_brief(draft, field_events=[]).splitlines()[-2]

    assert last_line.startswith("- Next step:") and "all required fields are accepted" in last_line


def test_brief_is_a_tagged_note_the_model_must_not_repeat():
    lines = render_state_brief(TicketDraft(), field_events=[]).splitlines()

    assert lines[0] == "<ticket_state>" and lines[-1] == "</ticket_state>"
    assert "never repeat" in lines[1]
