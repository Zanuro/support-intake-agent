"""Replays a scenario through the real session (factory-built, as `make chat` builds it) and
judges the record the session stored on disk."""

import asyncio
import io
import tempfile
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from enum import StrEnum
from functools import partial
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from intake_agent.channels import Channel, ScriptedChannel
from intake_agent.config import Settings
from intake_agent.domain.record import ChannelKind, ConversationRecord
from intake_agent.factory import StartupError, open_session_runner, open_voice_channel
from intake_agent.scenarios.clips import ClipToolUnavailableError, say_clips
from intake_agent.scenarios.spec import Scenario, customer_turns, mean_reply_ms, mismatches
from intake_agent.session import SessionRunner


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"  # the stored record differs from the expected outcome, or the run crashed
    SKIPPED = "skipped"  # a runtime it needs is missing; `problems` says which


class ScenarioResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario: str
    channel: ChannelKind
    model: str
    outcome: Outcome
    problems: list[str] = []  # mismatches, the crash, or the skip reason
    customer_turns: int = 0
    reply_ms: int | None = None  # mean agent reply latency stored in the record
    wall_s: float = 0.0  # the whole conversation, summary included
    record_path: str | None = None


type RunnerOpener = Callable[[Settings], AbstractAsyncContextManager[SessionRunner]]


async def run_scenario(
    scenario: Scenario,
    settings: Settings,
    *,
    channel: ChannelKind = ChannelKind.TEXT,
    open_runner: RunnerOpener = open_session_runner,
    say_command: str = "say",
) -> ScenarioResult:
    """Hold the scenario's conversation on `channel` (voice: the spoken lines as WAV clips through
    the real speech models) and compare the stored record with the expected one.
    Never raises for a scenario: a runtime that can't start is a skip with the reason, anything
    else that breaks is a failure naming the error, so one bad run doesn't stop the others."""
    started = time.perf_counter()
    result = partial(ScenarioResult, scenario=scenario.name, channel=channel)
    try:
        with tempfile.TemporaryDirectory(prefix="intake-memory-") as memory_dir:
            settings = _with_memory(scenario, settings, Path(memory_dir))
            earlier = await _hold_earlier(scenario, settings, open_runner)
            if channel is ChannelKind.VOICE:
                held = await _converse_by_voice(scenario, settings, open_runner, say_command)
            else:
                held = await _converse(ScriptedChannel(scenario.customer), settings, open_runner)
    except (StartupError, ClipToolUnavailableError) as exc:
        cause = exc.cause if isinstance(exc, StartupError) else exc
        problem = f"local model runtime unavailable — {cause}"
        return result(model=settings.llm_model, outcome=Outcome.SKIPPED, problems=[problem])
    except Exception as exc:  # report it and go on with the next scenario
        problem = f"crashed: {type(exc).__name__}: {exc}"
        return result(model=settings.llm_model, outcome=Outcome.FAILED, problems=[problem])
    stored, saved_to = held
    problems = [*earlier.problems, *mismatches(stored, scenario.expected)]
    problems += _recalled_from_earlier(stored, scenario, earlier.conversation_ids)
    return result(
        model=stored.metadata.models.get("chat", settings.llm_model),
        outcome=Outcome.FAILED if problems else Outcome.PASSED,
        problems=problems,
        customer_turns=customer_turns(stored),
        reply_ms=mean_reply_ms(stored),
        wall_s=time.perf_counter() - started,
        record_path=saved_to,
    )


class _Earlier(BaseModel):
    problems: list[str] = []
    conversation_ids: list[str] = []


def _with_memory(scenario: Scenario, settings: Settings, memory_dir: Path) -> Settings:
    """A scenario with earlier conversations gets a memory of its own (PRD 005): an empty folder
    per run, so runs never see each other's notes. Any other scenario runs without memory."""
    memory = "files" if scenario.earlier else "off"
    return settings.model_copy(update={"memory": memory, "memory_dir": memory_dir})


async def _hold_earlier(
    scenario: Scenario, settings: Settings, open_runner: RunnerOpener
) -> _Earlier:
    """The earlier conversations, in order, as text; each judged against its own outcome."""
    held = _Earlier()
    for number, earlier in enumerate(scenario.earlier, start=1):
        stored, _ = await _converse(ScriptedChannel(earlier.customer), settings, open_runner)
        held.problems += [f"earlier {number}: {p}" for p in mismatches(stored, earlier.expected)]
        held.conversation_ids.append(stored.conversation_id)
    return held


def _recalled_from_earlier(
    stored: ConversationRecord, scenario: Scenario, earlier_ids: list[str]
) -> list[str]:
    """A recall must be of the scenario's own last earlier conversation, not anything else."""
    if not scenario.expected.recalled or stored.recall is None or not stored.recall.contacts:
        return []
    recalled = stored.recall.contacts[0].conversation_id
    if earlier_ids and recalled != earlier_ids[-1]:
        return [f"recall: recalled {recalled}, expected the earlier {earlier_ids[-1]}"]
    return []


async def _converse_by_voice(
    scenario: Scenario, settings: Settings, open_runner: RunnerOpener, say_command: str
) -> tuple[ConversationRecord, str]:
    """The spoken lines become WAV clips the file-driven voice channel hears in order; replies
    are written as WAV files (not played). Clips and replies live in a temporary folder."""
    if scenario.spoken is None:
        raise NotVoiceCapableError(f"scenario {scenario.name} has no spoken lines")
    with tempfile.TemporaryDirectory(prefix="intake-voice-") as work:
        said, replies = Path(work) / "said", Path(work) / "replies"
        await asyncio.to_thread(said.mkdir)
        await say_clips(scenario.spoken, said, say_command=say_command)
        voice = settings.model_copy(update={"voice_input_dir": said, "voice_output_dir": replies})
        channel = await open_voice_channel(voice, output=io.StringIO())
        return await _converse(channel, settings, open_runner)


async def _converse(
    channel: Channel, settings: Settings, open_runner: RunnerOpener
) -> tuple[ConversationRecord, str]:
    """The record as the session stored it on disk (read back, not the in-memory copy)."""
    async with open_runner(settings) as runner:
        await runner.run(channel)
        saved_to = runner.saved_to
    if saved_to is None:
        raise RecordNotSavedError(f"the record was not saved to {settings.data_dir}")
    text = await asyncio.to_thread(Path(saved_to).read_text, encoding="utf-8")
    return ConversationRecord.model_validate_json(text), saved_to


class RecordNotSavedError(Exception):
    """The session could not store its record, so there is nothing to check."""


class NotVoiceCapableError(Exception):
    """A scenario without spoken lines was asked to run on the voice channel."""
