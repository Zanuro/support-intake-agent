"""SpeechToText on faster-whisper (ADR-C): Whisper via CTranslate2, int8 on CPU by default.

The vendor model is built by an injected loader, on first use, inside a worker thread; the module
imports `faster_whisper` only inside `load_whisper_model`, so importing this file stays light.
"""

import asyncio
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from intake_agent.speech.audio import is_silent
from intake_agent.speech.port import (
    Audio,
    SpeechModelUnavailableError,
    Transcript,
    TranscriptionFailedError,
)
from intake_agent.speech.transcripts import Segment, build_transcript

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
    ) -> None:
        self._load = load
        self._model_name = model
        self._cache_dir = cache_dir
        self._min_confidence = min_confidence
        self._engine: WhisperEngine | None = None
        self._lock = threading.Lock()

    @property
    def model_id(self) -> str:
        return f"faster-whisper:{self._model_name}"

    async def transcribe(self, audio: Audio) -> Transcript:
        return await asyncio.to_thread(self._transcribe, audio)

    def _transcribe(self, audio: Audio) -> Transcript:
        if is_silent(audio):  # Whisper tends to hallucinate "Thank you." on silence
            return Transcript.empty(audio.duration_s)
        engine = self._loaded()
        try:  # faster-whisper decodes lazily: errors surface while the segments are read
            raw_segments, info = engine.transcribe(
                _samples(audio), beam_size=BEAM_SIZE, vad_filter=True
            )
            segments = [
                Segment(s.text, s.start, s.end, s.avg_logprob, s.no_speech_prob)
                for s in raw_segments
            ]
        except (RuntimeError, ValueError) as exc:
            raise TranscriptionFailedError(
                f"Speech recognition ({self.model_id}) failed: {exc}"
            ) from exc
        return build_transcript(
            segments,
            language=info.language,
            duration_s=audio.duration_s,
            min_confidence=self._min_confidence,
        )

    async def check_ready(self) -> None:
        """Startup check: load the model now (downloading it on first use), not mid-conversation."""
        await asyncio.to_thread(self._loaded)

    def _loaded(self) -> WhisperEngine:
        with self._lock:
            if self._engine is None:
                self._engine = self._load_translated()
            return self._engine

    def _load_translated(self) -> WhisperEngine:
        try:
            return self._load()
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


def _samples(audio: Audio) -> NDArray[np.float32]:
    """16-bit PCM at any rate → float32 in [-1, 1] at 16 kHz, the waveform Whisper takes.

    Linear interpolation is enough for recognition (e.g. Kokoro's 24 kHz output)."""
    samples = np.frombuffer(audio.pcm, dtype="<i2").astype(np.float32) / PCM_FULL_SCALE
    if audio.sample_rate == WHISPER_SAMPLE_RATE:
        return samples
    count = round(len(samples) * WHISPER_SAMPLE_RATE / audio.sample_rate)
    positions = np.linspace(0, len(samples) - 1, num=count)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def load_whisper_model(
    model: str, device: str, compute_type: str, cache_dir: Path
) -> WhisperEngine:
    """The real faster-whisper model, downloaded from Hugging Face into `cache_dir` on first use.
    Imports faster_whisper (CTranslate2) here, not at module import."""
    from faster_whisper import WhisperModel

    return WhisperModel(
        model, device=device, compute_type=compute_type, download_root=str(cache_dir)
    )
