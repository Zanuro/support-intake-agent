import asyncio
import json
from datetime import UTC, datetime

import pytest

from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    Metadata,
    Summary,
    SummarySource,
)
from intake_agent.domain.ticket import Ticket, TicketDraft
from intake_agent.storage import JsonFileConversationRepository, StorageError

STARTED = datetime(2026, 12, 5, 23, 59, tzinfo=UTC)

# The schema v1 contract (ADR-E). Renaming or changing the meaning of a field needs a version
# bump; an additive field with a default (old v1 records still load) does not.
V1_TOP_LEVEL_FIELDS = {
    "schema_version",
    "conversation_id",
    "channel",
    "status",
    "close_reason",
    "started_at",
    "ended_at",
    "language",
    "ticket",
    "draft",
    "missing_fields",
    "field_events",
    "kb_lookups",  # additive, PRD 004
    "recall",  # additive, PRD 005
    "related_ticket_ids",  # additive, PRD 005
    "previous_conversation_ids",  # additive, PRD 005
    "turns",
    "summary",
    "summary_error",
    "errors",
    "metadata",
}
V1_SUMMARY_FIELDS = {"summary", "key_points", "customer_goal", "next_action", "generated_by"}

V1_DRAFT_FIELDS = {
    "order_number",
    "description",
    "category",
    "urgency",
    "customer_name",
    "contact_email",
}
V1_TICKET_FIELDS = {"ticket_id", *V1_DRAFT_FIELDS}


def make_record(conversation_id="c-1"):
    return ConversationRecord(
        conversation_id=conversation_id,
        channel=ChannelKind.TEXT,
        started_at=STARTED,
        metadata=Metadata(app_version="0.1.0", prompt_version="p", models={}, caps={}),
    )


async def test_record_is_written_as_schema_v1_json_under_its_start_date(tmp_path):
    repository = JsonFileConversationRepository(tmp_path)

    await repository.save(make_record("c-1"))

    path = tmp_path / "2026-12-05" / "c-1.json"
    raw = json.loads(path.read_text())
    assert set(raw) == V1_TOP_LEVEL_FIELDS
    assert raw["schema_version"] == "1"
    assert ConversationRecord.model_validate(raw) == make_record("c-1")


def test_a_v1_record_written_before_kb_lookups_existed_still_loads():
    raw = json.loads(make_record("c-1").model_dump_json())
    del raw["kb_lookups"]

    assert ConversationRecord.model_validate(raw).kb_lookups == []


async def test_draft_and_ticket_are_written_with_the_v1_ticket_field_set(tmp_path):
    draft = TicketDraft(
        order_number="NG-123456",
        description="Tent pole snapped",
        category="damaged_item",
        urgency="high",
    )
    record = make_record("c-2")
    record.draft = draft
    record.ticket = Ticket(ticket_id="t-1", **draft.model_dump())

    await JsonFileConversationRepository(tmp_path).save(record)

    raw = json.loads((tmp_path / "2026-12-05" / "c-2.json").read_text())
    assert set(raw["draft"]) == V1_DRAFT_FIELDS
    assert set(raw["ticket"]) == V1_TICKET_FIELDS
    assert (raw["ticket"]["category"], raw["ticket"]["urgency"]) == ("damaged_item", "high")


async def test_unwritable_data_dir_raises_storage_error(tmp_path):
    not_a_dir = tmp_path / "data"
    not_a_dir.write_text("I am a file")

    with pytest.raises(StorageError, match="c-1"):
        await JsonFileConversationRepository(not_a_dir).save(make_record("c-1"))


async def test_failed_replace_raises_storage_error_and_leaves_no_temp_file(tmp_path):
    blocked_target = tmp_path / "2026-12-05" / "c-1.json"
    blocked_target.mkdir(parents=True)  # a directory where the file should go

    with pytest.raises(StorageError):
        await JsonFileConversationRepository(tmp_path).save(make_record("c-1"))

    assert [p.name for p in blocked_target.parent.iterdir()] == ["c-1.json"]


async def test_summary_is_written_with_the_v1_summary_field_set(tmp_path):
    record = make_record("c-3")
    record.summary = Summary(
        summary="Tent pole snapped; ticket TKT-1 submitted.",
        key_points=["Order number: NG-123456"],
        customer_goal="Get the tent fixed.",
        next_action="Follow up on ticket TKT-1.",
        generated_by=SummarySource.FALLBACK,
    )
    record.summary_error = "summary_timeout: no summary within 15 s"

    await JsonFileConversationRepository(tmp_path).save(record)

    raw = json.loads((tmp_path / "2026-12-05" / "c-3.json").read_text())
    assert set(raw["summary"]) == V1_SUMMARY_FIELDS
    assert raw["summary"]["generated_by"] == "fallback"
    assert raw["summary_error"] == "summary_timeout: no summary within 15 s"


async def test_a_save_cancelled_mid_write_cannot_overwrite_a_later_save(tmp_path):
    """Ctrl-C while a turn's save is being written: the final save must win, not the old one."""
    repository = JsonFileConversationRepository(tmp_path)
    old = make_record()
    old.summary_error = "x" * 30_000_000  # big enough to still be writing when Ctrl-C lands
    newer = make_record()
    newer.summary_error = "final"

    first = asyncio.create_task(repository.save(old))
    await asyncio.sleep(0.005)  # its write is under way in a worker thread
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await repository.save(newer)
    await asyncio.get_running_loop().shutdown_default_executor()  # every write has finished

    stored = json.loads(repository.path_for(newer).read_text())
    assert stored["summary_error"] == "final"
