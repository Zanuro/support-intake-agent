"""faster-whisper STT adapter against a stand-in for the vendor model (no weights, no vendor lib).

The adapter gets a loader returning an object shaped like `faster_whisper.WhisperModel`; the real
model runs in the integration lane (`tests/integration/test_speech.py`).
"""

import io
import math
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from intake_agent.speech import (
    Audio,
    InvalidAudioError,
    RecordedAudio,
    SpeechErrorKind,
    SpeechModelUnavailableError,
    TranscriptionFailedError,
)
from intake_agent.speech.whisper_adapter import FasterWhisperSpeechToText

SPEECH = Audio(pcm=struct.pack("<4h", 0, 3000, 0, -3000) * 8_000, sample_rate=16_000)  # 2 s


@dataclass
class StandInSegment:
    text: str
    start: float
    end: float
    avg_logprob: float
    no_speech_prob: float


@dataclass
class StandInInfo:
    language: str
    language_probability: float
    duration: float


class StandInWhisper:
    """Answers `transcribe` like faster-whisper: a lazy segment generator plus info."""

    def __init__(
        self,
        segments: list[StandInSegment],
        language: str = "en",
        fails_with: Exception | None = None,
    ) -> None:
        self.segments = segments
        self.language = language
        self.fails_with = fails_with  # raised while the segments are read, as faster-whisper does
        self.calls: list[tuple[NDArray[np.float32], dict[str, object]]] = []

    def transcribe(self, audio: NDArray[np.float32], **options: object):
        self.calls.append((audio, options))
        return self._generate(), StandInInfo(self.language, 0.99, 2.0)

    def _generate(self) -> Iterator[StandInSegment]:
        yield from self.segments
        if self.fails_with is not None:
            raise self.fails_with


def adapter(model: StandInWhisper) -> FasterWhisperSpeechToText:
    return FasterWhisperSpeechToText(
        lambda: model, model="small", cache_dir=Path("/cache/whisper"), min_confidence=0.4
    )


async def test_speech_comes_back_as_text_with_language_confidence_and_duration():
    model = StandInWhisper(
        [StandInSegment(" Hola, mi pedido llegó tarde.", 0.0, 2.0, math.log(0.85), 0.01)],
        language="es",
    )

    transcript = await adapter(model).transcribe(SPEECH)

    assert transcript.text == "Hola, mi pedido llegó tarde."
    assert transcript.language == "es"
    assert transcript.confidence > 0.8
    assert not transcript.low_confidence
    assert transcript.duration_s == 2.0


@pytest.mark.parametrize(
    "audio",
    [Audio(pcm=b"", sample_rate=16_000), Audio(pcm=b"\x00\x00" * 32_000, sample_rate=16_000)],
    ids=["no audio", "2 s of silence"],
)
async def test_empty_or_silent_audio_is_an_empty_transcript_without_running_the_model(audio):
    model = StandInWhisper([StandInSegment(" Thank you.", 0.0, 2.0, -0.2, 0.9)])  # hallucination

    transcript = await adapter(model).transcribe(audio)

    assert transcript.is_empty
    assert transcript.duration_s == audio.duration_s
    assert model.calls == []


async def test_audio_at_another_rate_reaches_the_model_as_16_khz_samples_in_range():
    tts_rate_speech = Audio(pcm=struct.pack("<4h", 0, 32767, 0, -32768) * 6_000, sample_rate=24_000)
    model = StandInWhisper([StandInSegment(" Hello.", 0.0, 1.0, -0.1, 0.0)])

    transcript = await adapter(model).transcribe(tts_rate_speech)

    samples, options = model.calls[0]
    assert len(samples) == 16_000  # 1 s at Whisper's rate
    assert samples.dtype == "float32"
    assert -1.0 <= samples.min() < 0 < samples.max() <= 1.0
    assert options["vad_filter"] is True  # Whisper's own speech filter drops noise-only parts
    assert transcript.duration_s == 1.0


@pytest.mark.parametrize(
    "vendor_error",
    [RuntimeError("CTranslate2: out of memory"), ValueError("bad input shape")],
)
async def test_a_failure_inside_the_model_is_a_transcription_failure(vendor_error):
    model = StandInWhisper([StandInSegment(" Hi", 0.0, 1.0, -0.1, 0.0)], fails_with=vendor_error)

    with pytest.raises(TranscriptionFailedError, match="small") as caught:
        await adapter(model).transcribe(SPEECH)
    assert caught.value.kind is SpeechErrorKind.TRANSCRIPTION_FAILED
    assert caught.value.__cause__ is vendor_error


def failing_loader(error: Exception):
    def load() -> StandInWhisper:
        raise error

    return load


@pytest.mark.parametrize(
    ("load_error", "fix"),
    [
        (OSError("offline and not in the cache"), "the first run downloads"),
        (ValueError("Invalid model size 'huge'"), "INTAKE_STT_MODEL"),
        (RuntimeError("Unable to open file 'model.bin'"), "delete /cache/whisper"),
        (ImportError("libctranslate2.so: cannot open shared object file"), "uv sync"),
    ],
    ids=["weights missing, download failed", "unknown model size", "corrupt weights", "no lib"],
)
async def test_a_model_that_cannot_be_loaded_is_unavailable_with_the_fix(load_error, fix):
    stt = FasterWhisperSpeechToText(
        failing_loader(load_error), model="small", cache_dir=Path("/cache/whisper"),
        min_confidence=0.4,
    )  # fmt: skip

    with pytest.raises(SpeechModelUnavailableError, match="Fix:") as caught:
        await stt.check_ready()
    assert caught.value.kind is SpeechErrorKind.MODEL_UNAVAILABLE
    assert "small" in str(caught.value)
    assert fix in str(caught.value)


# --- GPU (Apple mps) with a cpu fallback (TASK-032) --------------------------------------------

HEARD = [StandInSegment(" My order is NG482913.", 0.0, 2.0, math.log(0.9), 0.01)]


def on_gpu(primary, fallback: StandInWhisper | None = None) -> FasterWhisperSpeechToText:
    """An adapter whose model loads on mps (`primary`: a stand-in, or the error loading raises),
    with a cpu fallback when `fallback` is given."""

    def load():
        if isinstance(primary, Exception):
            raise primary
        return primary

    return FasterWhisperSpeechToText(
        load,
        model="small",
        cache_dir=Path("/cache/whisper"),
        min_confidence=0.4,
        device="mps",
        fallback_load=(lambda: fallback) if fallback is not None else None,
    )


async def test_a_model_that_cannot_load_on_the_gpu_is_loaded_on_cpu_and_the_switch_is_noted():
    cpu = StandInWhisper(HEARD)
    stt = on_gpu(RuntimeError("Metal device not found"), fallback=cpu)

    await stt.check_ready()
    first = await stt.transcribe(SPEECH)
    second = await stt.transcribe(SPEECH)

    assert first.text == "My order is NG482913."
    assert first.device_fallback is not None
    assert "mps" in first.device_fallback and "Metal device not found" in first.device_fallback
    assert second.device_fallback is None  # said once
    assert len(cpu.calls) == 2


async def test_a_recognition_failure_on_the_gpu_is_retried_on_cpu_with_the_same_audio():
    gpu = StandInWhisper(HEARD, fails_with=RuntimeError("MPS kernel failed"))
    cpu = StandInWhisper(HEARD)
    stt = on_gpu(gpu, fallback=cpu)

    transcript = await stt.transcribe(SPEECH)
    await stt.transcribe(SPEECH)

    assert transcript.text == "My order is NG482913."
    assert "MPS kernel failed" in (transcript.device_fallback or "")
    assert len(gpu.calls) == 1  # never tried again once it failed
    assert len(cpu.calls) == 2
    assert np.array_equal(gpu.calls[0][0], cpu.calls[0][0])


async def test_a_failure_on_cpu_after_the_fallback_is_a_transcription_failure():
    gpu = StandInWhisper(HEARD, fails_with=RuntimeError("MPS kernel failed"))
    cpu = StandInWhisper(HEARD, fails_with=RuntimeError("out of memory"))

    with pytest.raises(TranscriptionFailedError, match="out of memory"):
        await on_gpu(gpu, fallback=cpu).transcribe(SPEECH)


async def test_without_a_fallback_a_gpu_failure_is_a_transcription_failure():
    gpu = StandInWhisper(HEARD, fails_with=RuntimeError("MPS kernel failed"))

    with pytest.raises(TranscriptionFailedError, match="MPS kernel failed"):
        await on_gpu(gpu).transcribe(SPEECH)


async def test_on_cpu_from_the_start_nothing_is_noted():
    transcript = await adapter(StandInWhisper(HEARD)).transcribe(SPEECH)

    assert transcript.device_fallback is None


# The web page's recordings (TASK-065): `make web` without a hosted key transcribes the browser's
# microphone clips with this same local Whisper, so voice works in the local page too.


def browser_clip(container: str, codec: str, seconds: float = 1.0) -> RecordedAudio:
    """A tone encoded the way browsers send it: webm/opus (Chrome, Firefox), mp4/aac (Safari)."""
    av = pytest.importorskip("av")
    buffer = io.BytesIO()
    with av.open(buffer, "w", format=container) as out:
        stream = out.add_stream(codec, rate=48_000)
        stream.layout = "mono"
        t = np.arange(int(48_000 * seconds)) / 48_000
        wave = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32).reshape(1, -1)
        frame = av.AudioFrame.from_ndarray(wave, format="flt", layout="mono")
        frame.sample_rate = 48_000
        for packet in [*stream.encode(frame), *stream.encode(None)]:
            out.mux(packet)
    suffix = "webm" if container == "webm" else "mp4"
    return RecordedAudio(
        data=buffer.getvalue(), content_type=f"audio/{suffix}", filename=f"turn.{suffix}"
    )


@pytest.mark.parametrize(("container", "codec"), [("webm", "libopus"), ("mp4", "aac")])
async def test_a_browser_recording_reaches_the_model_as_16_khz_samples(container, codec):
    model = StandInWhisper([StandInSegment(" Hola.", 0.0, 1.0, -0.1, 0.0)], language="es")

    transcript = await adapter(model).transcribe_file(browser_clip(container, codec))

    assert (transcript.text, transcript.language) == ("Hola.", "es")
    samples, _ = model.calls[0]
    assert samples.dtype == np.float32
    assert abs(len(samples) - 16_000) < 800  # one second, give or take the codec's padding
    assert 0.2 < float(np.abs(samples).max()) <= 1.0
    assert abs(transcript.duration_s - 1.0) < 0.05


async def test_a_recording_that_cannot_be_decoded_is_invalid_audio_and_never_reaches_the_model():
    model = StandInWhisper([StandInSegment(" Thank you.", 0.0, 1.0, -0.1, 0.0)])
    junk = RecordedAudio(data=b"not audio at all", content_type="audio/webm", filename="t.webm")

    with pytest.raises(InvalidAudioError):
        await adapter(model).transcribe_file(junk)

    assert model.calls == []
