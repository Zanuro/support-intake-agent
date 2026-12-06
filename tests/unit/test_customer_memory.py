"""CustomerMemory (PRD 005): files a note per closed conversation under hashed keys and recalls the
notes for the identifiers a later conversation accepted. A store failure is a problem to record,
never an exception: the conversation carries on without memory."""

from datetime import UTC, datetime, timedelta

import pytest

from intake_agent.clock import FakeClock
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.memory import MemoryEntry
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    Metadata,
    Summary,
    SummarySource,
)
from intake_agent.domain.ticket import Ticket, TicketDraft
from intake_agent.memory import (
    CustomerMemory,
    InMemoryMemoryStore,
    MemoryBadDataError,
    MemoryUnavailableError,
    Retention,
    entry_for,
    hashed_key,
)

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
SECRET = "test-memory-secret"
ORDER = "order_number:NG-123456"
EMAIL = "contact_email:dana@example.com"


def closed_record(conversation_id="c-1", *, closed_at=NOW, **draft):
    values = {"order_number": "NG-123456", **draft}
    record = ConversationRecord(
        conversation_id=conversation_id,
        channel=ChannelKind.TEXT,
        started_at=closed_at - timedelta(minutes=5),
        ended_at=closed_at,
        draft=TicketDraft.model_validate(values),
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )
    record.status = ConversationStatus.ABANDONED
    record.close_reason = CloseReason.CUSTOMER_LEFT
    record.missing_fields = []
    return record


def completed_record(conversation_id="c-1", *, closed_at=NOW, ticket_id="TKT-2H5MV2"):
    record = closed_record(
        conversation_id,
        closed_at=closed_at,
        description="The tent pole snapped",
        category="damaged_item",
        urgency="high",
        customer_name="Dana Whitfield",
        contact_email="dana@example.com",
    )
    record.status, record.close_reason = ConversationStatus.COMPLETE, CloseReason.CONFIRMED
    record.ticket = Ticket.model_validate({"ticket_id": ticket_id, **record.draft.model_dump()})
    record.summary = Summary(
        summary="Dana reported a snapped pole.",
        key_points=[],
        customer_goal="",
        next_action="",
        generated_by=SummarySource.LLM,
    )
    return record


def memory(store=None, *, clock=None, retention=None):
    return CustomerMemory(
        store if store is not None else InMemoryMemoryStore(),
        secret=SECRET,
        clock=clock or FakeClock(NOW, tick=timedelta(0)),
        retention=retention or Retention(),
    )


def test_an_entry_holds_the_ticket_note_and_no_personal_data():
    entry = entry_for(completed_record())

    assert entry is not None
    assert (entry.ticket_id, entry.category, entry.urgency) == (
        "TKT-2H5MV2",
        "damaged_item",
        "high",
    )
    assert (entry.status, entry.close_reason) == ("complete", "confirmed")
    assert entry.issue == "The tent pole snapped"
    assert entry.closed_at == NOW
    stored = entry.model_dump_json()
    for personal in ("Dana", "Whitfield", "dana@example.com", "NG-123456"):
        assert personal not in stored


def test_an_unfinished_conversation_keeps_what_was_still_missing():
    record = closed_record()
    record.missing_fields = ["description", "category", "urgency"]

    entry = entry_for(record)

    assert entry is not None and entry.ticket_id is None
    assert entry.missing_fields == ["description", "category", "urgency"]


def test_a_conversation_without_an_identifier_leaves_no_entry():
    record = closed_record()
    record.draft = TicketDraft(description="The tent pole snapped")

    assert entry_for(record) is None


def test_keys_are_hmac_hashes_that_depend_on_the_secret():
    key = hashed_key(SECRET, ORDER)

    assert key == hashed_key(SECRET, ORDER)
    assert key != hashed_key("another-secret", ORDER)
    assert key != hashed_key(SECRET, EMAIL)
    assert "123456" not in key and len(key.split(":")[-1]) == 64


async def test_a_remembered_conversation_is_recalled_by_its_order_number_and_its_email():
    store = InMemoryMemoryStore()
    assert await memory(store).remember(completed_record()) is None

    by_order = await memory(store).recall([ORDER], exclude="c-2")
    by_email = await memory(store).recall([EMAIL], exclude="c-2")

    assert [e.ticket_id for e in by_order.entries] == ["TKT-2H5MV2"]
    assert [e.ticket_id for e in by_email.entries] == ["TKT-2H5MV2"]
    assert by_order.problem is None


async def test_the_store_only_ever_sees_hashed_keys():
    store = InMemoryMemoryStore()

    await memory(store).remember(completed_record())

    assert set(store.keys) == {hashed_key(SECRET, ORDER), hashed_key(SECRET, EMAIL)}


async def test_recall_by_both_keys_gives_each_conversation_once_newest_first():
    store = InMemoryMemoryStore()
    await memory(store).remember(completed_record("c-1", closed_at=NOW - timedelta(days=2)))
    await memory(store).remember(completed_record("c-2", closed_at=NOW - timedelta(days=1)))

    recalled = await memory(store).recall([ORDER, EMAIL], exclude="c-3")

    assert [e.conversation_id for e in recalled.entries] == ["c-2", "c-1"]


async def test_an_unknown_identifier_recalls_nothing():
    store = InMemoryMemoryStore()
    await memory(store).remember(completed_record())

    recalled = await memory(store).recall(["order_number:NG-999999"], exclude="c-2")

    assert recalled.entries == [] and recalled.problem is None


async def test_the_current_conversation_is_never_recalled():
    store = InMemoryMemoryStore()
    await memory(store).remember(completed_record("c-1"))

    assert (await memory(store).recall([ORDER], exclude="c-1")).entries == []


async def test_entries_older_than_the_retention_are_not_recalled():
    store = InMemoryMemoryStore()
    await memory(store).remember(completed_record("old", closed_at=NOW - timedelta(days=31)))
    await memory(store).remember(completed_record("recent", closed_at=NOW - timedelta(days=29)))

    recalled = await memory(store).recall([ORDER], exclude="c-9")

    assert [e.conversation_id for e in recalled.entries] == ["recent"]


async def test_at_most_keep_entries_are_kept_per_key():
    store = InMemoryMemoryStore(retention=Retention(keep=2))
    for day in range(4):
        record = completed_record(f"c-{day}", closed_at=NOW - timedelta(days=4 - day))
        await memory(store).remember(record)

    recalled = await memory(store).recall([ORDER], exclude="x")

    assert [e.conversation_id for e in recalled.entries] == ["c-3", "c-2"]


async def test_remembering_a_conversation_without_identifiers_writes_nothing():
    store = InMemoryMemoryStore()
    record = closed_record()
    record.draft = TicketDraft()

    assert await memory(store).remember(record) is None
    assert store.keys == []


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (MemoryUnavailableError("memory store timed out"), "memory_unavailable"),
        (MemoryBadDataError("stored notes are not valid JSON"), "memory_bad_data"),
    ],
)
async def test_a_failing_store_is_a_problem_not_an_exception(failure, kind):
    failing = memory(InMemoryMemoryStore(fail_with=failure))

    recalled = await failing.recall([ORDER], exclude="c-2")
    remembered = await failing.remember(completed_record())

    assert recalled.entries == []
    assert recalled.problem is not None and recalled.problem.kind == kind
    assert remembered is not None and remembered.kind == kind
    assert str(failure) in remembered.message


async def test_an_entry_from_a_store_is_a_memory_entry():
    store = InMemoryMemoryStore()
    await memory(store).remember(completed_record())

    (entry,) = (await memory(store).recall([ORDER], exclude="x")).entries

    assert isinstance(entry, MemoryEntry)


# --- Safer recall (TASK-024): a note knows its email (hashed); recall says whether it matches ----


async def test_a_note_carries_its_email_hashed_never_in_clear():
    store = InMemoryMemoryStore()
    memory = CustomerMemory(store, secret=SECRET, clock=FakeClock(NOW))

    await memory.remember(completed_record())

    [note] = (await memory.recall([ORDER], exclude="other")).entries
    assert note.email_key == hashed_key(SECRET, EMAIL)
    assert "dana" not in note.model_dump_json()


@pytest.mark.parametrize(
    ("verify_with", "matched"),
    [
        ([], False),  # the order number alone
        ([EMAIL], True),  # with the email on file
        (["contact_email:someone.else@example.com"], False),
    ],
)
async def test_a_contact_found_by_order_number_is_matched_only_by_the_same_email(
    verify_with, matched
):
    memory = CustomerMemory(InMemoryMemoryStore(), secret=SECRET, clock=FakeClock(NOW))
    await memory.remember(completed_record())

    [note] = (await memory.recall([ORDER], exclude="other", verify_with=verify_with)).entries

    assert note.email_matched is matched


async def test_a_contact_found_by_its_email_is_matched():
    memory = CustomerMemory(InMemoryMemoryStore(), secret=SECRET, clock=FakeClock(NOW))
    await memory.remember(completed_record())

    [note] = (await memory.recall([EMAIL], exclude="other")).entries

    assert note.email_matched is True


async def test_a_conversation_without_an_email_leaves_a_note_nobody_can_match():
    memory = CustomerMemory(InMemoryMemoryStore(), secret=SECRET, clock=FakeClock(NOW))
    await memory.remember(closed_record(description="The stove leaks gas"))

    [note] = (await memory.recall([ORDER], exclude="other", verify_with=[EMAIL])).entries

    assert note.email_key is None and note.email_matched is False
