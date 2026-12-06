"""The line code says when memory recalls an earlier contact (PRD 005): the date, the ticket id, the
category and the short issue, in the conversation language; never a name or email."""

from datetime import UTC, date, datetime

import pytest

from intake_agent.agent.replies import recall_line
from intake_agent.domain.language import Language
from intake_agent.domain.memory import MemoryEntry

TODAY = date(2026, 12, 6)
TICKETED = MemoryEntry(
    conversation_id="c-1",
    closed_at=datetime(2026, 12, 5, 17, 30, tzinfo=UTC),
    status="complete",
    close_reason="confirmed",
    ticket_id="TKT-2H5MV2",
    category="damaged_item",
    urgency="high",
    issue="The tent pole snapped",
    language="en",
    email_matched=True,  # the customer gave the email on file (TASK-024)
)
UNFINISHED = MemoryEntry(
    conversation_id="c-2",
    closed_at=datetime(2026, 11, 20, 9, 0, tzinfo=UTC),
    status="abandoned",
    close_reason="customer_left",
    issue="The stove leaks gas",
    missing_fields=["urgency"],
)
UNFINISHED_MATCHED = UNFINISHED.model_copy(update={"email_matched": True})


def test_a_ticketed_contact_is_named_by_date_ticket_category_and_issue_then_asked_about():
    said = recall_line(TICKETED, today=TODAY, language=Language.EN, ask=True)

    assert said == (
        "I see you contacted us on 5 December about a damaged item: ticket TKT-2H5MV2, "
        '"The tent pole snapped". Is this about the same issue, or something new?'
    )


def test_without_the_question_only_the_contact_is_said():
    said = recall_line(TICKETED, today=TODAY, language=Language.EN, ask=False)

    assert said.endswith('"The tent pole snapped".')
    assert "?" not in said


def test_a_contact_from_today_says_earlier_today():
    today = TICKETED.closed_at.date()

    assert "earlier today" in recall_line(TICKETED, today=today, language=Language.EN, ask=False)


def test_an_unfinished_contact_says_it_was_not_finished():
    said = recall_line(UNFINISHED_MATCHED, today=TODAY, language=Language.EN, ask=False)

    assert said == (
        'I see you contacted us on 20 November about "The stove leaks gas", but that request '
        "wasn't finished."
    )


def test_an_unfinished_contact_without_an_issue_still_reads_well():
    blank = UNFINISHED_MATCHED.model_copy(update={"issue": ""})

    said = recall_line(blank, today=TODAY, language=Language.EN, ask=False)

    assert said == "I see you contacted us on 20 November, but that request wasn't finished."


@pytest.mark.parametrize(
    ("language", "words"),
    [
        (Language.ES, ["5 de diciembre", "un artículo dañado", "TKT-2H5MV2", "¿"]),
        (Language.PT, ["5 de dezembro", "um item danificado", "TKT-2H5MV2", "mesmo problema"]),
    ],
)
def test_the_line_is_written_in_the_conversation_language(language, words):
    said = recall_line(TICKETED, today=TODAY, language=language, ask=True)

    for word in words:
        assert word in said


# --- Safer recall (TASK-024): the issue line only when the email matches too ----------------------


def test_without_a_matching_email_the_line_names_the_ticket_and_kind_of_problem_only():
    said = recall_line(
        TICKETED.model_copy(update={"email_matched": False}),
        today=TODAY,
        language=Language.EN,
        ask=True,
    )

    assert said == (
        "I see you contacted us on 5 December about a damaged item: ticket TKT-2H5MV2. "
        "Is this about the same issue, or something new?"
    )
    assert "tent pole" not in said


@pytest.mark.parametrize("language", [Language.ES, Language.PT])
def test_the_short_line_exists_in_every_language(language):
    said = recall_line(
        TICKETED.model_copy(update={"email_matched": False}),
        today=TODAY,
        language=language,
        ask=False,
    )

    assert "TKT-2H5MV2" in said and "tent pole" not in said


def test_an_unfinished_contact_without_a_matching_email_does_not_say_what_it_was_about():
    said = recall_line(UNFINISHED, today=TODAY, language=Language.EN, ask=False)

    assert said == "I see you contacted us on 20 November, but that request wasn't finished."
