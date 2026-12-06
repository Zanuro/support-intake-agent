"""Records the demo conversations by voice on the configured models, again until a run shows what
it is meant to show (I/O edge: `say`, the speech models, the chat model, files).

A run is one real conversation through the file-driven voice channel, as `make voice` holds it
with `INTAKE_VOICE_INPUT_DIR` / `INTAKE_VOICE_OUTPUT_DIR`: the customer's lines spoken into WAV
clips by macOS `say`, the replies spoken by Kokoro into WAV files. Nothing is edited afterwards.
"""

import asyncio
import io
import shutil
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from intake_agent.config import Settings
from intake_agent.demo.spec import DemoConversation, judge
from intake_agent.demo.timeline import Beat, UnpairedAudioError, pair_audio
from intake_agent.domain.record import ConversationRecord
from intake_agent.factory import open_session_runner, open_voice_channel
from intake_agent.scenarios.clips import ClipGenerationError, say_clips
from intake_agent.scenarios.runner import RecordNotSavedError


class HeldRun(BaseModel):
    """One recorded conversation: the stored record and the audio of both sides, in order."""

    model_config = ConfigDict(frozen=True)

    record: ConversationRecord
    record_path: Path
    clips: list[Path]
    replies: list[Path]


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


type Hold = Callable[[DemoConversation, Path], Awaitable[HeldRun]]


async def record_until_shown(
    conversation: DemoConversation,
    folder: Path,
    *,
    attempts: int,
    hold: Hold,
    report: Callable[[str], None],
) -> Accepted:
    """The first of up to `attempts` runs (each in `folder/attempt-N`) that shows what the
    conversation must show and whose audio pairs with its turns. A missing tool or model
    (StartupError, ClipToolUnavailableError) is raised at once: retrying can't fix it."""
    problems: list[str] = []
    for attempt in range(1, attempts + 1):
        try:
            run = await hold(conversation, folder / f"attempt-{attempt}")
        except (ClipGenerationError, RecordNotSavedError) as exc:
            problems = [f"crashed: {type(exc).__name__}: {exc}"]
        else:
            problems = judge(run.record, conversation)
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
    conversation: DemoConversation, folder: Path, *, settings: Settings
) -> HeldRun:
    """Speak the lines into `folder/clips`, hold the conversation, replies into
    `folder/replies`, the record into `folder/records`. A folder left by an earlier
    `make demo` is replaced. Raises StartupError / ClipToolUnavailableError when a tool or model
    is missing, ClipGenerationError / RecordNotSavedError when this run broke."""
    await asyncio.to_thread(_fresh, folder)
    clips_dir, replies_dir, records = folder / "clips", folder / "replies", folder / "records"
    clips = await say_clips(conversation.spoken, clips_dir, voice=conversation.voice)
    here = settings.model_copy(
        update={
            "voice_input_dir": clips_dir,
            "voice_output_dir": replies_dir,
            "data_dir": records,
            "fallback_data_dir": records,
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
    return HeldRun(
        record=ConversationRecord.model_validate_json(text),
        record_path=Path(saved_to),
        clips=clips,
        replies=replies,
    )


def _fresh(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)
    (folder / "clips").mkdir(parents=True)
