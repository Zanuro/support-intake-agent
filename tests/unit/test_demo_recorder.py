"""Small models vary run to run, so a demo conversation is recorded again until a run shows what it
is meant to show; every attempt is reported, none is edited, and after the last one the demo stops
with a labelled reason instead of publishing a run that doesn't show it."""

from pathlib import Path

import pytest

from intake_agent.demo.recorder import HeldRun, NotRecordedError, record_until_shown
from intake_agent.demo.spec import DemoConversation
from intake_agent.domain.record import ConversationRecord
from intake_agent.scenarios.clips import ClipGenerationError, ClipToolUnavailableError

AT = "2026-12-06T10:00:00Z"
CONVERSATION = DemoConversation.model_validate(
    {
        "name": "happy_path",
        "title": "Happy path",
        "shows": ["A ticket"],
        "spoken": ["Yes."],
        "expected": {"status": "complete", "close_reasons": ["confirmed"]},
    }
)


def held(status: str, *, replies: int = 2) -> HeldRun:
    record = ConversationRecord.model_validate(
        {
            "conversation_id": "c1",
            "channel": "voice",
            "status": status,
            "close_reason": "confirmed",
            "started_at": AT,
            "turns": [
                {"index": 0, "role": "agent", "text": "Hi.", "at": AT},
                {"index": 1, "role": "customer", "text": "Yes.", "at": AT},
                {"index": 2, "role": "agent", "text": "Done.", "at": AT},
            ],
            "metadata": {"app_version": "1", "prompt_version": "1", "models": {}, "caps": {}},
        }
    )
    return HeldRun(
        record=record,
        record_path=Path("r.json"),
        clips=[Path("01.wav")],
        replies=[Path(f"reply-{n:03d}.wav") for n in range(1, replies + 1)],
    )


def holding(*runs):
    """Stands in for the voice conversation: each call returns (or raises) the next outcome."""
    outcomes = list(runs)
    folders = []

    async def hold(conversation, folder, *, memory_from=None):
        folders.append((folder, memory_from) if memory_from else folder)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return hold, folders


async def test_the_first_run_that_shows_the_outcome_is_kept_with_its_attempt_number(tmp_path):
    hold, folders = holding(held("incomplete"), held("complete"))
    said = []

    accepted = await record_until_shown(
        CONVERSATION, tmp_path, attempts=3, hold=hold, report=said.append
    )

    assert accepted.attempt == 2 and accepted.run.record.status == "complete"
    assert [len(b.text) > 0 for b in accepted.beats] == [True, True, True]
    assert folders == [tmp_path / "attempt-1", tmp_path / "attempt-2"]
    assert said[0].startswith("happy_path attempt 1/3: status: incomplete")
    assert said[1] == "happy_path attempt 2/3: shows what it should"


async def test_a_run_whose_audio_does_not_pair_with_its_turns_is_not_kept(tmp_path):
    hold, _ = holding(held("complete", replies=3), held("complete"))
    said = []

    accepted = await record_until_shown(
        CONVERSATION, tmp_path, attempts=2, hold=hold, report=said.append
    )

    assert accepted.attempt == 2
    assert "3 reply files for 2 agent turns" in said[0]


async def test_a_clip_that_cannot_be_spoken_counts_as_a_failed_attempt(tmp_path):
    hold, _ = holding(
        ClipGenerationError("`say` could not speak line 1: bad voice"), held("complete")
    )
    said = []

    accepted = await record_until_shown(
        CONVERSATION, tmp_path, attempts=2, hold=hold, report=said.append
    )

    assert accepted.attempt == 2
    assert "crashed: ClipGenerationError: `say` could not speak line 1" in said[0]


async def test_after_the_last_attempt_the_demo_stops_with_the_last_problems(tmp_path):
    hold, _ = holding(held("incomplete"), held("abandoned"))

    with pytest.raises(NotRecordedError, match=r"happy_path: no run in 2 attempts.*abandoned"):
        await record_until_shown(CONVERSATION, tmp_path, attempts=2, hold=hold, report=print)


async def test_a_missing_tool_is_not_retried(tmp_path):
    hold, folders = holding(ClipToolUnavailableError("need macOS `say`"))

    with pytest.raises(ClipToolUnavailableError):
        await record_until_shown(CONVERSATION, tmp_path, attempts=3, hold=hold, report=print)
    assert len(folders) == 1


# --- the returning customer (TASK-027) ---------------------------------------------------------

RETURNING = CONVERSATION.model_copy(update={"name": "returning", "returns_after": "happy_path"})


def earlier_run(tmp_path) -> HeldRun:
    return held("complete").model_copy(update={"memory_dir": tmp_path / "kept" / "memory"})


async def test_every_attempt_of_a_returning_conversation_starts_from_the_earlier_kept_memory(
    tmp_path,
):
    """Not from the memory a discarded attempt left: each attempt gets the earlier run's folder."""
    earlier = earlier_run(tmp_path)
    hold, folders = holding(held("incomplete"), held("complete"))

    with pytest.raises(NotRecordedError):  # these runs recalled nothing: judged below
        await record_until_shown(
            RETURNING, tmp_path, attempts=2, hold=hold, report=print, earlier=earlier
        )

    assert folders == [
        (tmp_path / "attempt-1", earlier.memory_dir),
        (tmp_path / "attempt-2", earlier.memory_dir),
    ]


async def test_a_returning_run_is_judged_against_the_earlier_kept_record(tmp_path):
    hold, _ = holding(held("complete"))
    said = []

    with pytest.raises(NotRecordedError):
        await record_until_shown(
            RETURNING,
            tmp_path,
            attempts=1,
            hold=hold,
            report=said.append,
            earlier=earlier_run(tmp_path),
        )
    assert "recall: recalled nothing, expected the earlier conversation c1" in said[0]


def test_a_fresh_memory_folder_is_blank_or_a_copy_of_the_earlier_one(tmp_path):
    from intake_agent.demo.recorder import fresh_memory

    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "abc.json").write_text("[]", encoding="utf-8")
    target = tmp_path / "attempt-2" / "memory"
    target.mkdir(parents=True)
    (target / "stale.json").write_text("[]", encoding="utf-8")

    fresh_memory(target, None)
    assert list(target.iterdir()) == []
    fresh_memory(target, kept)
    assert sorted(p.name for p in target.iterdir()) == ["abc.json"]
    assert (kept / "abc.json").exists()  # the kept run's memory is copied, never moved


def test_sentence_audio_is_joined_into_the_agent_turn_it_belongs_to(tmp_path):
    from intake_agent.demo.recorder import reply_audio_by_turn
    from intake_agent.speech import Audio
    from intake_agent.speech.audio import read_wav, write_wav

    record = held("complete").record
    record.turns[0].text = "Hello. What happened?"
    clips = []
    for i in range(3):
        path = tmp_path / f"sentence-{i}.wav"
        write_wav(path, Audio(bytes([i, 0]), 16000))
        clips.append(path)
    turns = reply_audio_by_turn(record, clips, tmp_path)
    assert [read_wav(p).pcm for p in turns] == [bytes([0, 0, 1, 0]), bytes([2, 0])]
