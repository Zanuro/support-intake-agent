"""Speech suite (ADR-C evidence): the committed clips through the configured recogniser (word
error rate, order-number exact match, detected language, confidence) and critical values through
the reply voice and back through the recogniser (TTS → STT round trip)."""

import asyncio
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, ConfigDict

from intake_agent.channels.spoken import speakable
from intake_agent.config import Settings
from intake_agent.domain.utterances import repair_spoken_order
from intake_agent.evals.datasets import RoundTripValue, SpeechClip, SpeechDataset
from intake_agent.evals.metrics import (
    heard_back,
    order_digits_heard,
    order_number_in,
    percentile,
    word_error_rate,
    words,
)
from intake_agent.evals.report import format_value
from intake_agent.evals.results import (
    UNAVAILABLE,
    CaseFailure,
    Metric,
    SuiteResult,
    Table,
    Unit,
    crashed,
    share,
)
from intake_agent.factory import Speech, make_speech
from intake_agent.speech import SpeechModelUnavailableError
from intake_agent.speech.audio import read_wav

SUITE = "speech"
type SpeechMaker = Callable[[Settings], Speech]
_SAID = {
    "order_number": "Your order number is {}.",
    "ticket_id": "Your ticket number is {}.",
    "email": "Your email address is {}.",
}


class ClipResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    clip: SpeechClip
    heard: str
    language: str | None
    confidence: float
    stt_ms: float


class RoundTripResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: RoundTripValue
    heard: str
    tts_ms: float


async def run_speech(
    dataset: SpeechDataset,
    settings: Settings,
    *,
    root: Path,
    make_speech: SpeechMaker = make_speech,
    stt_models: Sequence[str] = (),
) -> SuiteResult:
    """The suite on the configured recogniser; with several `stt_models` (the first is the one
    reported), each is measured and a comparison table added."""
    sizes = list(stt_models) or [settings.stt_model]
    results = [
        await _measure(dataset, settings.model_copy(update={"stt_model": size}), root, make_speech)
        for size in sizes
    ]
    main = results[0]
    if len(sizes) == 1 or main.skip_reason is not None:
        return main
    table = _comparison(sizes, results)
    return main.model_copy(update={"tables": [*main.tables, table]})


def _comparison(sizes: Sequence[str], results: Sequence[SuiteResult]) -> Table:
    rows = [
        [metric.label, *(_value(result, metric.key) for result in results)]
        for metric in results[0].metrics
    ]
    return Table(title="Whisper model comparison", columns=["metric", *sizes], rows=rows)


def _value(result: SuiteResult, key: str) -> str:
    if result.skip_reason is not None:
        return f"skipped: {result.skip_reason.removeprefix(UNAVAILABLE)}"
    metric = result.find(key)
    return "-" if metric is None else format_value(metric)


async def _measure(
    dataset: SpeechDataset, settings: Settings, root: Path, make_speech: SpeechMaker
) -> SuiteResult:
    speech = make_speech(settings)
    try:
        await speech.stt.check_ready()
        await speech.tts.check_ready()
    except SpeechModelUnavailableError as exc:
        return SuiteResult.unavailable(SUITE, exc)
    failures: list[CaseFailure] = []
    clips = [await _hear(speech, clip, root, failures) for clip in dataset.clips]
    trips = [await _round_trip(speech, value, failures) for value in dataset.round_trip]
    heard = [c for c in clips if c is not None]
    tripped = [t for t in trips if t is not None]
    return SuiteResult(
        suite=SUITE,
        cases=len(clips) + len(trips),
        metrics=_metrics(heard, tripped, settings.stt_min_confidence),
        tables=[_clip_table(heard)],
        failures=failures + _misses(heard, tripped),
    )


async def _hear(
    speech: Speech, clip: SpeechClip, root: Path, failures: list[CaseFailure]
) -> ClipResult | None:
    try:
        audio = await asyncio.to_thread(read_wav, root / clip.file)
        started = time.perf_counter()
        transcript = await speech.stt.transcribe(audio)
    except Exception as exc:  # report it and go on with the next case
        failures.append(CaseFailure(case=clip.id, detail=crashed(exc)))
        return None
    return ClipResult(
        clip=clip,
        heard=transcript.text,
        language=transcript.language,
        confidence=transcript.confidence,
        stt_ms=(time.perf_counter() - started) * 1000,
    )


async def _round_trip(
    speech: Speech, value: RoundTripValue, failures: list[CaseFailure]
) -> RoundTripResult | None:
    try:
        started = time.perf_counter()
        audio = await speech.tts.synthesize(speakable(_SAID[value.kind].format(value.value)), "en")
        tts_ms = (time.perf_counter() - started) * 1000
        transcript = await speech.stt.transcribe(audio)
    except Exception as exc:  # report it and go on with the next case
        failures.append(CaseFailure(case=value.id, detail=crashed(exc)))
        return None
    return RoundTripResult(value=value, heard=transcript.text, tts_ms=tts_ms)


def _metrics(
    clips: Sequence[ClipResult], trips: Sequence[RoundTripResult], min_confidence: float
) -> list[Metric]:
    reference_words = sum(len(words(c.clip.text)) for c in clips)
    edits = sum(word_error_rate(c.clip.text, c.heard) * len(words(c.clip.text)) for c in clips)
    with_order = [c for c in clips if c.clip.order_number is not None]
    return [
        Metric(
            key="wer",
            label="STT word error rate (all clips)",
            value=edits / reference_words if reference_words else None,
            unit=Unit.RATE,
        ),
        share(
            "order_exact_rate",
            "Order number heard exactly",
            [order_number_in(c.heard) == c.clip.order_number for c in with_order],
        ),
        share(
            "order_after_repair_rate",
            "Order number exact after the intake prefix repair",
            [
                order_number_in(repair_spoken_order(c.heard, c.language)) == c.clip.order_number
                for c in with_order
            ],
        ),
        share(
            "order_digits_rate",
            "Order number digits heard (prefix may differ)",
            [order_digits_heard(c.clip.order_number or "", c.heard) for c in with_order],
        ),
        share(
            "language_rate",
            "Language detected right",
            [c.language == c.clip.language for c in clips],
        ),
        Metric(
            key="mean_confidence",
            label="Mean STT confidence",
            value=mean(c.confidence for c in clips) if clips else None,
            unit=Unit.SCORE,
        ),
        share(
            "low_confidence_rate",
            f"Clips below the {min_confidence:g} confidence floor (re-asked in voice)",
            [c.confidence < min_confidence for c in clips],
        ),
        share(
            "round_trip_rate",
            "Critical values heard back exactly (TTS → STT)",
            [heard_back(t.value.kind, t.value.value, t.heard) for t in trips],
        ),
        Metric(
            key="stt_p50_ms",
            label="STT p50 per clip",
            value=percentile([c.stt_ms for c in clips], 50),
            unit=Unit.MS,
        ),
        Metric(
            key="tts_p50_ms",
            label="TTS p50 per value",
            value=percentile([t.tts_ms for t in trips], 50),
            unit=Unit.MS,
        ),
    ]


def _clip_table(clips: Sequence[ClipResult]) -> Table:
    return Table(
        title="Per clip",
        columns=["clip", "lang", "heard as", "confidence", "WER", "transcript"],
        rows=[
            [
                c.clip.id,
                c.clip.language,
                c.language or "-",
                f"{c.confidence:.2f}",
                f"{word_error_rate(c.clip.text, c.heard):.0%}",
                c.heard,
            ]
            for c in clips
        ],
    )


def _misses(clips: Sequence[ClipResult], trips: Sequence[RoundTripResult]) -> list[CaseFailure]:
    found = [
        CaseFailure(
            case=c.clip.id, detail=f"order number heard as {order_number_in(c.heard)}: {c.heard!r}"
        )
        for c in clips
        if c.clip.order_number is not None and order_number_in(c.heard) != c.clip.order_number
    ]
    found += [
        CaseFailure(case=t.value.id, detail=f"{t.value.value} heard back as {t.heard!r}")
        for t in trips
        if not heard_back(t.value.kind, t.value.value, t.heard)
    ]
    return found
