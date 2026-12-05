import pytest

from intake_agent.domain.ticket import FieldName, ProposedValues, TicketDraft, apply, missing


@pytest.mark.parametrize(
    "spoken",
    ["NG-123456", "ng-123456", "  NG 123456 ", "ng123456"],
)
def test_valid_order_number_is_normalised_into_the_draft(spoken):
    draft, results = apply(TicketDraft(), ProposedValues(order_number=spoken))

    assert draft.order_number == "NG-123456"
    assert [(r.field, r.accepted) for r in results] == [("order_number", True)]


@pytest.mark.parametrize(
    ("proposed", "reason_code"),
    [
        ("NG-12", "bad_format"),
        ("NG-1234567", "bad_format"),
        ("AB-123456", "bad_format"),
        ("   ", "empty"),
    ],
)
def test_invalid_order_number_is_rejected_with_reason_and_hint(proposed, reason_code):
    previous = TicketDraft(order_number="NG-654321")

    draft, results = apply(previous, ProposedValues(order_number=proposed))

    assert draft == previous
    [result] = results
    assert not result.accepted
    assert result.reason_code == reason_code
    assert result.hint is not None
    assert "NG-" in result.hint and "6 digits" in result.hint


def test_order_number_is_missing_until_a_valid_one_is_accepted():
    assert missing(TicketDraft()) == [FieldName.ORDER_NUMBER]

    rejected, _ = apply(TicketDraft(), ProposedValues(order_number="NG-12"))
    assert missing(rejected) == [FieldName.ORDER_NUMBER]

    accepted, _ = apply(rejected, ProposedValues(order_number="NG-123456"))
    assert missing(accepted) == []
