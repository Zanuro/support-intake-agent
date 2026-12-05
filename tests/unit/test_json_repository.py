import json
from datetime import UTC, datetime

import pytest

from intake_agent.domain.record import ChannelKind, ConversationRecord, Metadata
from intake_agent.storage import JsonFileConversationRepository, StorageError

STARTED = datetime(2026, 12, 5, 23, 59, tzinfo=UTC)

# The schema v1 contract (ADR-E). Changing this set after PRD 001 ships needs a version bump.
V1_TOP_LEVEL_FIELDS = {
    "schema_version",
    "conversation_id",
    "channel",
    "status",
    "started_at",
    "ended_at",
    "language",
    "ticket",
    "draft",
    "missing_fields",
    "field_events",
    "turns",
    "errors",
    "metadata",
}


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
