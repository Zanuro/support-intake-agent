"""Latency suite: each stage of a voice turn timed on this machine. Per clip and run: the
recogniser hears the clip, the agent answers it as a first turn (every LLM call timed), and the
reply voice speaks the answer. Playback is not counted (it lasts as long as the audio). One
untimed turn first loads the chat model."""

import asyncio
import time
from collections.abc import Coroutine, Sequence
from pathlib import Path
from statistics import mean

from intake_agent.agent import IntakeAgent
from intake_agent.agent.replies import read_back
from intake_agent.channels.spoken import speakable
from intake_agent.config import Settings
from intake_agent.domain.intake_state import IntakeState
from intake_agent.evals.datasets import SpeechClip, SpeechDataset
from intake_agent.evals.extraction import FIRST_TURN_HISTORY, ModelsOpener
from intake_agent.evals.metrics import percentile
from intake_agent.evals.results import UNAVAILABLE, Metric, SuiteResult, Table, Unit
from intake_agent.evals.speech import SpeechMaker
from intake_agent.evals.timing import TimedChatModel
from intake_agent.factory import Speech, StartupError, make_speech, open_models
from intake_agent.speech import SpeechModelUnavailableError
from intake_agent.speech.audio import read_wav

SUITE = "latency"
STT, CALL, TURN, TTS, VOICE = (
    "STT per utterance",
    "LLM per call",
    "Agent turn (all LLM calls)",
    "TTS per reply",
    "Voice turn (STT + turn + TTS)",
)


async def run_latency(
    dataset: SpeechDataset,
    settings: Settings,
    *,
    root: Path,
    runs: int = 1,
    open_models: ModelsOpener = open_models,
    make_speech: SpeechMaker = make_speech,
) -> SuiteResult:
    speech, gap = await _ready_speech(make_speech(settings))
    timings: dict[str, list[float]] = {stage: [] for stage in (STT, CALL, TURN, TTS, VOICE)}
    try:
        async with open_models(settings) as models:
            chat = TimedChatModel(models.chat)
            agent = IntakeAgent(chat, max_llm_calls=settings.max_llm_calls_per_turn)
            await agent.respond(IntakeState().begin_turn("Hi"), history=FIRST_TURN_HISTORY)
            chat.calls_ms.clear()
            for _ in range(runs):
                for clip in dataset.clips:
                    await _voice_turn(clip, root, speech, agent, timings)
            timings[CALL] = list(chat.calls_ms)
    except StartupError as exc:
        return SuiteResult.unavailable(SUITE, exc.cause)
    result = _result(timings, len(dataset.clips) * runs)
    if gap is None:
        return result
    note = f"STT, TTS and voice turns not measured: {UNAVAILABLE}{gap}"
    return result.model_copy(update={"notes": [note]})


async def _ready_speech(speech: Speech) -> tuple[Speech | None, SpeechModelUnavailableError | None]:
    """The speech models, loaded; or None and why (the agent turns are timed anyway)."""
    try:
        await speech.stt.check_ready()
        await speech.tts.check_ready()
    except SpeechModelUnavailableError as exc:
        return None, exc
    return speech, None


async def _voice_turn(
    clip: SpeechClip,
    root: Path,
    speech: Speech | None,
    agent: IntakeAgent,
    timings: dict[str, list[float]],
) -> None:
    if speech is None:  # no speech models: the agent answers the clip's text
        turn_ms, _ = await _timed(_answer(agent, clip.text))
        timings[TURN].append(turn_ms)
        return
    audio = await asyncio.to_thread(read_wav, root / clip.file)
    stt_ms, transcript = await _timed(speech.stt.transcribe(audio))
    turn_ms, reply = await _timed(_answer(agent, transcript.text or clip.text))
    tts_ms, _ = await _timed(speech.tts.synthesize(speakable(reply), transcript.language))
    for stage, ms in ((STT, stt_ms), (TURN, turn_ms), (TTS, tts_ms)):
        timings[stage].append(ms)
    timings[VOICE].append(stt_ms + turn_ms + tts_ms)


async def _answer(agent: IntakeAgent, utterance: str) -> str:
    """The reply to a first customer message (the read-back when code writes it)."""
    outcome = await agent.respond(IntakeState().begin_turn(utterance), history=FIRST_TURN_HISTORY)
    return outcome.reply or read_back(outcome.draft)


async def _timed[T](work: Coroutine[object, object, T]) -> tuple[float, T]:
    started = time.perf_counter()
    result = await work
    return (time.perf_counter() - started) * 1000, result


def _result(timings: dict[str, list[float]], cases: int) -> SuiteResult:
    return SuiteResult(
        suite=SUITE,
        cases=cases,
        metrics=[
            _p50("turn_p50_ms", "Agent turn p50 (text turn)", timings[TURN]),
            _p95("turn_p95_ms", "Agent turn p95", timings[TURN]),
            _p50("voice_turn_p50_ms", "Voice turn p50 (STT + turn + TTS)", timings[VOICE]),
            _p95("voice_turn_p95_ms", "Voice turn p95", timings[VOICE]),
        ],
        tables=[
            Table(
                title="Per stage (ms)",
                columns=["stage", "n", "p50", "p95", "mean"],
                rows=[_row(stage, values) for stage, values in timings.items()],
            )
        ],
    )


def _p50(key: str, label: str, values: Sequence[float]) -> Metric:
    return Metric(key=key, label=label, value=percentile(values, 50), unit=Unit.MS)


def _p95(key: str, label: str, values: Sequence[float]) -> Metric:
    return Metric(key=key, label=label, value=percentile(values, 95), unit=Unit.MS)


def _row(stage: str, values: Sequence[float]) -> list[str]:
    if not values:
        return [stage, "0", "-", "-", "-"]
    shown = [percentile(values, 50), percentile(values, 95), mean(values)]
    return [stage, str(len(values)), *(f"{v:.0f}" for v in shown if v is not None)]
