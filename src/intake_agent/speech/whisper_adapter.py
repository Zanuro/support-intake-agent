"""SpeechToText on faster-whisper (ADR-C): Whisper via CTranslate2, on the Apple GPU (`mps`)
when there is one, else int8 on CPU.

The vendor model is built by an injected loader, on first use, inside a worker thread; the module
imports `faster_whisper` only inside `load_whisper_model`, so importing this file stays light.
CTranslate2's Metal backend is experimental: with a `fallback_load`, any failure to load or to
recognise on the GPU moves recognition to the cpu for good (the same audio is tried again), and
the next transcript says so (`device_fallback`), so the conversation record keeps it.
"""

import asyncio
import io
import logging
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from intake_agent.speech.audio import is_silent
from intake_agent.speech.port import (
    Audio,
    InvalidAudioError,
    RecordedAudio,
    SpeechModelUnavailableError,
    Transcript,
    TranscriptionFailedError,
)
from intake_agent.speech.transcripts import Segment, build_transcript

log = logging.getLogger("intake_agent.speech")

PCM_FULL_SCALE = 32768.0
WHISPER_SAMPLE_RATE = 16_000
BEAM_SIZE = 5


class WhisperSegment(Protocol):
    @property
    def text(self) -> str: ...
    @property
    def start(self) -> float: ...
    @property
    def end(self) -> float: ...
    @property
    def avg_logprob(self) -> float: ...
    @property
    def no_speech_prob(self) -> float: ...


class WhisperInfo(Protocol):
    @property
    def language(self) -> str: ...


class WhisperEngine(Protocol):
    """The part of `faster_whisper.WhisperModel` this adapter uses."""

    def transcribe(
        self, audio: NDArray[np.float32], *, beam_size: int, vad_filter: bool
    ) -> tuple[Iterable[WhisperSegment], WhisperInfo]: ...


class FasterWhisperSpeechToText:
    def __init__(
        self,
        load: Callable[[], WhisperEngine],
        *,
        model: str,
        cache_dir: Path,
        min_confidence: float,
        device: str = "cpu",
        fallback_load: Callable[[], WhisperEngine] | None = None,
    ) -> None:
        """`load` builds the model on `device`; `fallback_load` (on cpu) takes over if it fails."""
        self._load = load
        self._model_name = model
        self._cache_dir = cache_dir
        self._min_confidence = min_confidence
        self._device = device
        self._fallback_load = fallback_load
        self._engine: WhisperEngine | None = None
        self._on_cpu = device == "cpu"
        self._fallback_note: str | None = None  # why the cpu took over, until a transcript says it
        self._lock = threading.Lock()

    @property
    def model_id(self) -> str:
        return f"faster-whisper:{self._model_name}"

    async def transcribe(self, audio: Audio) -> Transcript:
        return await asyncio.to_thread(self._transcribe, audio)

    async def transcribe_file(self, recording: RecordedAudio) -> Transcript:
        """A browser's microphone clip (webm/opus, mp4/aac...) for the local page (TASK-065):
        decoded here, then heard like the terminal's audio."""
        audio = await asyncio.to_thread(decode_recording, recording)
        return await self.transcribe(audio)

    def _transcribe(self, audio: Audio) -> Transcript:
        if is_silent(audio):  # Whisper tends to hallucinate "Thank you." on silence
            return Transcript.empty(audio.duration_s)
        samples = _samples(audio)
        engine = self._loaded()
        try:
            segments, language = _recognise(engine, samples)
        except (RuntimeError, ValueError) as exc:
            engine = self._fall_back(f"recognition on {self._device} failed ({exc})")
            if engine is None:
                raise TranscriptionFailedError(
                    f"Speech recognition ({self.model_id}) failed: {exc}"
                ) from exc
            try:
                segments, language = _recognise(engine, samples)
            except (RuntimeError, ValueError) as cpu_exc:
                raise TranscriptionFailedError(
                    f"Speech recognition ({self.model_id}) failed on cpu too: {cpu_exc}"
                ) from cpu_exc
        transcript = build_transcript(
            segments,
            language=language,
            duration_s=audio.duration_s,
            min_confidence=self._min_confidence,
        )
        return transcript.model_copy(update={"device_fallback": self._take_fallback_note()})

    async def check_ready(self) -> None:
        """Startup check: load the model now (downloading it on first use), not mid-conversation."""
        await asyncio.to_thread(self._loaded)

    def _loaded(self) -> WhisperEngine:
        with self._lock:
            if self._engine is None:
                try:
                    self._engine = self._load_translated(self._load)
                except SpeechModelUnavailableError as exc:
                    if self._fallback_load is None:
                        raise
                    self._engine = self._cpu_engine(
                        self._fallback_load, f"loading on {self._device} failed ({exc})"
                    )
            return self._engine

    def _fall_back(self, why: str) -> WhisperEngine | None:
        """The cpu model in place of the GPU one; None when there is nothing to fall back to."""
        with self._lock:
            if self._fallback_load is None or self._on_cpu:
                return None
            self._engine = self._cpu_engine(self._fallback_load, why)
            return self._engine

    def _cpu_engine(self, load: Callable[[], WhisperEngine], why: str) -> WhisperEngine:
        """Load the cpu model (the caller holds the lock) and remember why for the next
        transcript."""
        log.warning("Whisper %s %s; recognising on cpu from now on", self._model_name, why)
        engine = self._load_translated(load)
        self._on_cpu = True
        self._fallback_note = f"Whisper {why}; recognising on cpu from now on"
        return engine

    def _take_fallback_note(self) -> str | None:
        with self._lock:
            note, self._fallback_note = self._fallback_note, None
            return note

    def _load_translated(self, load: Callable[[], WhisperEngine]) -> WhisperEngine:
        try:
            return load()
        except ImportError as exc:  # broken install, missing native library
            raise SpeechModelUnavailableError(
                f"faster-whisper (for model {self._model_name}) could not be imported ({exc}). "
                "Fix: run `uv sync`."
            ) from exc
        except (ValueError, OSError, RuntimeError) as exc:
            raise SpeechModelUnavailableError(self._load_problem(exc)) from exc

    def _load_problem(self, exc: Exception) -> str:
        """What went wrong loading the model, and the fix."""
        name, cache = self._model_name, self._cache_dir
        if isinstance(exc, ValueError):  # faster-whisper: "Invalid model size ..."
            return (
                f"INTAKE_STT_MODEL={name} is not a faster-whisper model ({exc}). Fix: set "
                "INTAKE_STT_MODEL to tiny, base, small or medium."
            )
        if isinstance(exc, OSError):  # Hugging Face download / offline cache miss
            return (
                f"Whisper model {name} is not in {cache} and could not be downloaded ({exc}). "
                "Fix: connect to the internet and start again (the first run downloads the "
                f"weights, about 0.5 GB for small, into {cache})."
            )
        return (  # CTranslate2 could not read the weights or use the device / compute type
            f"Whisper model {name} in {cache} could not be loaded ({exc}). Fix: delete {cache} "
            "and start again to download it afresh, or check INTAKE_STT_DEVICE / "
            "INTAKE_STT_COMPUTE_TYPE."
        )


def _recognise(engine: WhisperEngine, samples: NDArray[np.float32]) -> tuple[list[Segment], str]:
    """Segments and detected language. faster-whisper decodes lazily: errors surface while the
    segments are read, so they are read here."""
    raw_segments, info = engine.transcribe(samples, beam_size=BEAM_SIZE, vad_filter=True)
    segments = [
        Segment(s.text, s.start, s.end, s.avg_logprob, s.no_speech_prob) for s in raw_segments
    ]
    return segments, info.language


def _samples(audio: Audio) -> NDArray[np.float32]:
    """16-bit PCM at any rate → float32 in [-1, 1] at 16 kHz, the waveform Whisper takes.

    Linear interpolation is enough for recognition (e.g. Kokoro's 24 kHz output)."""
    samples = np.frombuffer(audio.pcm, dtype="<i2").astype(np.float32) / PCM_FULL_SCALE
    if audio.sample_rate == WHISPER_SAMPLE_RATE:
        return samples
    count = round(len(samples) * WHISPER_SAMPLE_RATE / audio.sample_rate)
    positions = np.linspace(0, len(samples) - 1, num=count)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def decode_recording(recording: RecordedAudio) -> Audio:
    """A recording in a container format → 16-bit mono PCM at 16 kHz, with PyAV (FFmpeg; it
    comes with faster-whisper). faster-whisper's own `decode_audio` passes an option PyAV 19 no
    longer takes, so the decoding is done here."""
    import av

    pcm = bytearray()
    try:
        with av.open(io.BytesIO(recording.data), mode="r") as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=WHISPER_SAMPLE_RATE)
            frames = [*container.decode(audio=0), None]  # None flushes the resampler
            for frame in frames:
                for out in resampler.resample(frame):
                    pcm += bytes(out.planes[0])[: out.samples * 2]
    except (av.FFmpegError, ValueError, IndexError) as exc:
        raise InvalidAudioError(
            f"The recording ({recording.content_type}, {len(recording.data)} bytes) could not "
            f"be decoded: {exc}"
        ) from exc
    return Audio(pcm=bytes(pcm), sample_rate=WHISPER_SAMPLE_RATE)


def load_whisper_model(
    model: str, device: str, compute_type: str, cache_dir: Path
) -> WhisperEngine:
    """The real faster-whisper model, downloaded from Hugging Face into `cache_dir` on first use.
    Imports faster_whisper (CTranslate2) here, not at module import."""
    from faster_whisper import WhisperModel

    return WhisperModel(
        model, device=device, compute_type=compute_type, download_root=str(cache_dir)
    )
