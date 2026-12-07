"""Records the demo conversations by voice on the configured models, again until a run shows what
it is meant to show (I/O edge: `say`, the speech models, the chat model, files).

A run is one real conversation through the file-driven voice channel, as `make voice` holds it
with `INTAKE_VOICE_INPUT_DIR` / `INTAKE_VOICE_OUTPUT_DIR`: the customer's lines spoken into WAV
clips by macOS `say`, the replies spoken by Kokoro into WAV files. Nothing is edited afterwards.

Every run has memory across sessions on (TASK-027): JSON files in its own `memory/` folder, blank,
or for a returning customer a copy of the folder the earlier conversation's kept run left. So a
discarded attempt's notes never reach another run, and each `make demo` starts blank.
"""

import asyncio
import io
import shutil
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, SecretStr

from intake_agent.channels.spoken import sentences, speakable
from intake_agent.config import Settings
from intake_agent.demo.spec import DemoConversation, judge
from intake_agent.demo.timeline import Beat, UnpairedAudioError, pair_audio
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.factory import open_session_runner, open_voice_channel
from intake_agent.scenarios.clips import ClipGenerationError, say_clips
from intake_agent.scenarios.runner import RecordNotSavedError
from intake_agent.speech import Audio, InvalidAudioError
from intake_agent.speech.audio import read_wav, write_wav

# The demo's memory keys are hashed with their own secret, never one from `.env`: a kept run's
# notes stay readable by a later `make demo ONLY=…` whatever the environment.
DEMO_MEMORY_SECRET = SecretStr("intake-agent-demo-memory")


class HeldRun(BaseModel):
    """One recorded conversation: the stored record and the audio of both sides, in order."""

    model_config = ConfigDict(frozen=True)

    record: ConversationRecord
    record_path: Path
    clips: list[Path]
    replies: list[Path]
    memory_dir: Path | None = None  # the run's memory as it closed (TASK-027)


class Accepted(BaseModel):
    """The run kept for the demo, and on which attempt it came."""

    model_config = ConfigDict(frozen=True)

    name: str
    attempt: int
    attempts_allowed: int
    run: HeldRun
    beats: list[Beat]


class NotRecordedError(Exception):
    """No attempt showed the conversation's outcome; the message names the last problems."""


class Hold(Protocol):
    """Holds one run in `folder`, its memory starting as a copy of `memory_from` (else blank)."""

    def __call__(
        self, conversation: DemoConversation, folder: Path, *, memory_from: Path | None = None
    ) -> Awaitable[HeldRun]: ...


async def record_until_shown(
    conversation: DemoConversation,
    folder: Path,
    *,
    attempts: int,
    hold: Hold,
    report: Callable[[str], None],
    earlier: HeldRun | None = None,
) -> Accepted:
    """The first of up to `attempts` runs (each in `folder/attempt-N`) that shows what the
    conversation must show and whose audio pairs with its turns. A missing tool or model
    (StartupError, ClipToolUnavailableError) is raised at once: retrying can't fix it.
    `earlier`: the kept run of the conversation this one `returns_after`; every attempt starts
    from its memory and is judged against its record."""
    problems: list[str] = []
    memory_from = earlier.memory_dir if earlier is not None else None
    for attempt in range(1, attempts + 1):
        try:
            run = await hold(conversation, folder / f"attempt-{attempt}", memory_from=memory_from)
        except (
            ClipGenerationError,
            RecordNotSavedError,
            UnpairedAudioError,
            InvalidAudioError,
        ) as exc:
            problems = [f"crashed: {type(exc).__name__}: {exc}"]
        else:
            problems = judge(run.record, conversation, earlier.record if earlier else None)
            try:
                beats = pair_audio(run.record, run.clips, run.replies)
            except UnpairedAudioError as exc:
                problems.append(str(exc))
            if not problems:
                report(f"{conversation.name} attempt {attempt}/{attempts}: shows what it should")
                return Accepted(
                    name=conversation.name,
                    attempt=attempt,
                    attempts_allowed=attempts,
                    run=run,
                    beats=beats,
                )
        report(f"{conversation.name} attempt {attempt}/{attempts}: {'; '.join(problems)}")
    raise NotRecordedError(
        f"{conversation.name}: no run in {attempts} attempts showed the intended outcome "
        f"(last: {'; '.join(problems)})"
    )


def voice_hold(settings: Settings) -> Hold:
    """Holds a conversation by voice on `settings`' models (the real ones for the demo)."""
    return partial(hold_by_voice, settings=settings)


async def hold_by_voice(
    conversation: DemoConversation,
    folder: Path,
    *,
    settings: Settings,
    memory_from: Path | None = None,
) -> HeldRun:
    """Speak the lines into `folder/clips`, hold the conversation, replies into
    `folder/replies`, the record into `folder/records`, memory in `folder/memory` (a copy of
    `memory_from`, else blank). A folder left by an earlier `make demo` is replaced. Raises
    StartupError / ClipToolUnavailableError when a tool or model is missing,
    ClipGenerationError / RecordNotSavedError when this run broke."""
    await asyncio.to_thread(_fresh, folder)
    clips_dir, replies_dir, records = folder / "clips", folder / "replies", folder / "records"
    memory = folder / "memory"
    await asyncio.to_thread(fresh_memory, memory, memory_from)
    clips = await say_clips(conversation.spoken, clips_dir, voice=conversation.voice)
    here = settings.model_copy(
        update={
            "voice_input_dir": clips_dir,
            "voice_output_dir": replies_dir,
            "data_dir": records,
            "fallback_data_dir": records,
            "memory": "files",
            "memory_dir": memory,
            "memory_secret": DEMO_MEMORY_SECRET,
        }
    )
    channel = await open_voice_channel(here, output=io.StringIO())
    async with open_session_runner(here) as runner:
        await runner.run(channel)
        saved_to = runner.saved_to
    if saved_to is None:
        raise RecordNotSavedError(f"the record was not saved to {records}")
    text = await asyncio.to_thread(Path(saved_to).read_text, encoding="utf-8")
    replies = await asyncio.to_thread(lambda: sorted(replies_dir.glob("reply-*.wav")))
    record = ConversationRecord.model_validate_json(text)
    replies = await asyncio.to_thread(reply_audio_by_turn, record, replies, replies_dir)
    return HeldRun(
        record=record,
        record_path=Path(saved_to),
        clips=clips,
        replies=replies,
        memory_dir=memory,
    )


def reply_audio_by_turn(record: ConversationRecord, clips: list[Path], folder: Path) -> list[Path]:
    """Kokoro writes one WAV per sentence. Preserve every sample, grouped by the speaking turn."""
    agent_turns = [turn for turn in record.turns if turn.role is Speaker.AGENT]
    counts = [len(sentences(speakable(turn.text, turn.language or "en"))) for turn in agent_turns]
    if sum(counts) != len(clips) or not all(counts):
        raise UnpairedAudioError(f"{len(clips)} reply clips for {sum(counts)} spoken sentences")
    offset = 0
    replies = []
    for turn, count in zip(agent_turns, counts, strict=True):
        parts = [read_wav(path) for path in clips[offset : offset + count]]
        rate = parts[0].sample_rate
        if any(part.sample_rate != rate for part in parts):
            raise UnpairedAudioError(f"reply {turn.index} has inconsistent sample rates")
        target = folder / f"turn-{turn.index:03d}.wav"
        write_wav(target, Audio(b"".join(part.pcm for part in parts), rate))
        replies.append(target)
        offset += count
    return replies


def _fresh(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)
    (folder / "clips").mkdir(parents=True)


def fresh_memory(target: Path, source: Path | None) -> None:
    """`target` as a blank memory folder, or as a copy of `source` (left untouched)."""
    if target.exists():
        shutil.rmtree(target)
    if source is None:
        target.mkdir(parents=True)
    else:
        shutil.copytree(source, target)
