"""JsonFileMemoryStore (PRD 005): the terminal's memory, one JSON file per hashed key under
`data/memory/`, replaced atomically."""

from datetime import UTC, datetime, timedelta

import pytest

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory import MemoryBadDataError, MemoryUnavailableError, Retention
from intake_agent.memory.json_files import JsonFileMemoryStore

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
KEY = "intake:memory:" + "a" * 64
OTHER = "intake:memory:" + "b" * 64


def note(conversation_id="c-1", closed_at=NOW):
    return MemoryEntry(
        conversation_id=conversation_id,
        closed_at=closed_at,
        status="complete",
        close_reason="confirmed",
        ticket_id="TKT-2H5MV2",
        issue="The tent pole snapped",
    )


async def test_a_remembered_note_is_recalled_from_its_file(tmp_path):
    store = JsonFileMemoryStore(tmp_path / "memory")

    await store.remember(note(), [KEY])

    assert await store.recall([KEY]) == [note()]
    assert await store.recall([OTHER]) == []
    assert [p.name for p in (tmp_path / "memory").iterdir()] == ["a" * 64 + ".json"]


async def test_nothing_remembered_yet_recalls_nothing(tmp_path):
    assert await JsonFileMemoryStore(tmp_path / "none").recall([KEY]) == []


async def test_a_file_keeps_the_newest_notes_within_the_retention(tmp_path):
    store = JsonFileMemoryStore(tmp_path, Retention(keep=2))
    for day in range(3):
        await store.remember(note(f"c-{day}", NOW + timedelta(days=day)), [KEY])

    assert [n.conversation_id for n in await store.recall([KEY])] == ["c-2", "c-1"]


async def test_notes_past_the_maximum_age_are_dropped_on_the_next_write(tmp_path):
    store = JsonFileMemoryStore(tmp_path, Retention(max_age=timedelta(days=30)))
    await store.remember(note("old", NOW - timedelta(days=31)), [KEY])

    await store.remember(note("new", NOW), [KEY])

    assert [n.conversation_id for n in await store.recall([KEY])] == ["new"]


async def test_no_temporary_file_is_left_behind(tmp_path):
    store = JsonFileMemoryStore(tmp_path)

    await store.remember(note(), [KEY, OTHER])

    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".json", ".json"]


async def test_an_unreadable_file_is_bad_data_on_recall(tmp_path):
    (tmp_path / ("a" * 64 + ".json")).write_text("{not json", encoding="utf-8")

    with pytest.raises(MemoryBadDataError):
        await JsonFileMemoryStore(tmp_path).recall([KEY])


async def test_an_unreadable_file_is_replaced_on_remember_and_reported(tmp_path):
    (tmp_path / ("a" * 64 + ".json")).write_text('[{"conversation_id": 1}]', encoding="utf-8")
    store = JsonFileMemoryStore(tmp_path)

    with pytest.raises(MemoryBadDataError, match="replaced"):
        await store.remember(note(), [KEY])

    assert await store.recall([KEY]) == [note()]


async def test_a_folder_that_cannot_be_written_is_unavailable(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the folder should be", encoding="utf-8")
    store = JsonFileMemoryStore(blocked)

    with pytest.raises(MemoryUnavailableError):
        await store.remember(note(), [KEY])
    with pytest.raises(MemoryUnavailableError):
        await store.recall([KEY])
