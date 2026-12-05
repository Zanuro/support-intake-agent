"""Replies code writes itself: the read-back and the closing lines (wording is pinned loosely)."""

import pytest

from intake_agent.agent.replies import closing_line, read_back
from intake_agent.domain.fields import Category, FieldName, Urgency
from intake_agent.domain.intake_state import CloseReason
from intake_agent.domain.ticket import TicketDraft

DRAFT = TicketDraft(
    order_number="NG-123456",
    description="The tent pole snapped on first use",
    category=Category.DAMAGED_ITEM,
    urgency=Urgency.HIGH,
)


def test_read_back_states_every_value_in_friendly_words_and_asks_to_confirm():
    text = read_back(DRAFT)

    assert "NG-123456" in text
    assert "The tent pole snapped on first use" in text
    assert "a damaged item" in text and "high urgency" in text
    assert "damaged_item" not in text and "_" not in text
    assert "yes" in text.lower() and "change" in text.lower()
    assert "submitted" not in text.lower() and "created" not in text.lower()


@pytest.mark.parametrize("category", list(Category))
def test_every_category_and_urgency_has_a_friendly_label(category):
    for urgency in Urgency:
        text = read_back(DRAFT.model_copy(update={"category": category, "urgency": urgency}))
        assert category.value not in text or "_" not in category.value
        assert "_" not in text


def test_complete_closing_reads_the_ticket_id_back_and_spells_it():
    text = closing_line(CloseReason.CONFIRMED, missing=[], ticket_id="TKT-7K4Q2M")

    assert "TKT-7K4Q2M" in text
    assert "T K T, 7 K 4 Q 2 M" in text
    assert "submitted" in text.lower()


@pytest.mark.parametrize(
    "reason",
    [
        CloseReason.REASK_CAP,
        CloseReason.TURN_CAP,
        CloseReason.LLM_CALL_CAP,
        CloseReason.CANNOT_PROVIDE,
        CloseReason.OUT_OF_SCOPE,
    ],
)
def test_incomplete_closing_names_the_missing_fields_in_customer_words(reason):
    text = closing_line(reason, missing=[FieldName.ORDER_NUMBER, FieldName.URGENCY], ticket_id=None)

    assert "order number and urgency" in text
    assert "saved" in text and "_" not in text
    assert "is submitted" not in text.lower()


def test_closing_while_waiting_for_confirmation_says_the_ticket_is_not_submitted():
    text = closing_line(CloseReason.TURN_CAP, missing=[], ticket_id=None)

    assert "not confirmed" in text and "not submitted" in text


def test_goodbye_closing_says_what_was_saved():
    text = closing_line(CloseReason.CUSTOMER_LEFT, missing=[FieldName.URGENCY], ticket_id=None)

    assert "stop here" in text and "saved" in text and "urgency" in text


def test_read_back_adds_no_second_full_stop_after_a_description_that_has_one():
    text = read_back(DRAFT.model_copy(update={"description": "The pole snapped."}))

    assert '"The pole snapped."' in text and '."' + "." not in text


def test_missing_fields_are_listed_without_awkward_possessives():
    text = closing_line(
        CloseReason.CUSTOMER_LEFT, missing=[FieldName.CATEGORY, FieldName.URGENCY], ticket_id=None
    )

    assert "still needs: kind of problem and urgency" in text
    assert "your kind of problem" not in text
