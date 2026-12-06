"""What a closed conversation leaves in memory (PRD 005): a small note, never the transcript, keyed
by the identifiers the customer gave."""

from datetime import UTC, datetime

from intake_agent.domain.memory import ISSUE_MAX_CHARS, issue_line, memory_keys
from intake_agent.domain.ticket import TicketDraft


def test_keys_are_the_accepted_order_number_and_email_in_normalised_form():
    draft = TicketDraft(order_number="NG-123456", contact_email="dana@example.com")

    assert memory_keys(draft) == ["order_number:NG-123456", "contact_email:dana@example.com"]


def test_no_identifier_means_no_key():
    assert memory_keys(TicketDraft(description="The tent pole snapped")) == []


def test_issue_line_is_the_customers_description():
    assert issue_line("The tent pole snapped", summary=None, name=None) == "The tent pole snapped"


def test_issue_line_drops_order_numbers_emails_and_the_customers_name():
    said = "Dana Whitfield here, order ng 123456 / NG-654321, email dana@example.com: pole snapped"

    line = issue_line(said, summary=None, name="Dana Whitfield")

    for leaked in ("Dana", "Whitfield", "123456", "654321", "dana@example.com"):
        assert leaked not in line
    assert "pole snapped" in line


def test_a_long_issue_line_is_cut_at_a_word_with_an_ellipsis():
    said = "The tent pole snapped the first time I set it up in the wind " * 4

    line = issue_line(said, summary=None, name=None)

    assert len(line) <= ISSUE_MAX_CHARS
    assert line.endswith("…")
    assert said.startswith(line.removesuffix("…"))


def test_without_a_description_the_summarys_first_sentence_is_used():
    summary = "The customer asked about order NG-123456 but left. No ticket was filed."

    assert (
        issue_line(None, summary=summary, name=None) == "The customer asked about order … but left"
    )


def test_nothing_to_say_gives_an_empty_issue_line():
    assert issue_line(None, summary=None, name=None) == ""


def test_an_entry_round_trips_as_json():
    from intake_agent.domain.memory import MemoryEntry

    entry = MemoryEntry.model_validate(
        {
            "conversation_id": "c-1",
            "closed_at": datetime(2026, 12, 5, 10, 0, tzinfo=UTC),
            "status": "complete",
            "close_reason": "confirmed",
            "ticket_id": "TKT-2H5MV2",
            "category": "damaged_item",
            "urgency": "high",
            "issue": "The tent pole snapped.",
            "language": "en",
            "missing_fields": [],
        }
    )

    assert MemoryEntry.model_validate_json(entry.model_dump_json()) == entry


def test_the_issue_line_drops_its_closing_punctuation_so_it_can_be_quoted_in_a_sentence():
    assert issue_line("The pole snapped, so it's a damaged item.", summary=None, name=None) == (
        "The pole snapped, so it's a damaged item"
    )
