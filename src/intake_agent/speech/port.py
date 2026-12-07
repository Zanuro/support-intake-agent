"""Speech ports (ADR-C): what the app needs from speech-to-text and text-to-speech.

No vendor imports. Audio is 16-bit little-endian mono PCM plus its sample rate: compact, written to
WAV by the standard library, and what sound devices play and record.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

SAMPLE_WIDTH_BYTES = 2  # 16-bit PCM


class SpeechErrorKind(StrEnum):
    """How a speech step failed; the `kind` of an `errors[]` entry (stage `stt` / `tts`)."""

    MODEL_UNAVAILABLE = "model_unavailable"
    INVALID_AUDIO = "invalid_audio"
    TRANSCRIPTION_FAILED = "transcription_failed"
    SYNTHESIS_FAILED = "synthesis_failed"


class SpeechError(Exception):
    """A speech step failed. Adapters translate vendor exceptions into a subclass of this; the
    message is fit to show as a labelled line (it names the fix where there is one)."""

    kind: SpeechErrorKind


class SpeechModelUnavailableError(SpeechError):
    """The model can't be loaded: weights missing and not downloadable, corrupt, or an unknown
    model/voice in the settings. The message ends with the fix."""

    kind = SpeechErrorKind.MODEL_UNAVAILABLE


class InvalidAudioError(SpeechError):
    """The audio can't be used (not a WAV file, not 16-bit mono PCM)."""

    kind = SpeechErrorKind.INVALID_AUDIO


class TranscriptionFailedError(SpeechError):
    """The recogniser failed on this utterance (runtime error inside the model)."""

    kind = SpeechErrorKind.TRANSCRIPTION_FAILED


class SynthesisFailedError(SpeechError):
    """The voice model failed on this reply (runtime error inside the model or phonemiser)."""

    kind = SpeechErrorKind.SYNTHESIS_FAILED


@dataclass(frozen=True)
class Audio:
    pcm: bytes  # 16-bit little-endian mono samples
    sample_rate: int

    def __post_init__(self) -> None:
        if len(self.pcm) % SAMPLE_WIDTH_BYTES or self.sample_rate <= 0:
            raise InvalidAudioError(
                f"Audio must be whole 16-bit samples at a positive sample rate (got "
                f"{len(self.pcm)} bytes at {self.sample_rate} Hz)"
            )

    @property
    def duration_s(self) -> float:
        return len(self.pcm) / SAMPLE_WIDTH_BYTES / self.sample_rate


@dataclass(frozen=True)
class RecordedAudio:
    """A recording in a container format (e.g. a browser's `audio/webm` or `audio/mp4`), passed
    to a hosted recogniser as is: the server never decodes it."""

    data: bytes
    content_type: str  # e.g. "audio/webm"
    filename: str  # e.g. "turn.webm": some endpoints read the format from the extension


class Transcript(BaseModel):
    """What the recogniser heard in one utterance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    language: str | None  # detected language code, e.g. "en"; None when nothing was heard
    duration_s: float  # length of the audio
    confidence: float = Field(ge=0.0, le=1.0)  # how sure the recogniser is of the words
    low_confidence: bool  # below the configured minimum: better to ask again than to trust it
    # Set once, on the first transcript after recognition moved from the GPU to the cpu: why.
    device_fallback: str | None = None

    @classmethod
    def empty(cls, duration_s: float) -> "Transcript":
        """Nothing was heard (silence, noise, no audio): not an error, and not low confidence."""
        return cls(
            text="", language=None, duration_s=duration_s, confidence=0.0, low_confidence=False
        )

    @property
    def is_empty(self) -> bool:
        return not self.text


class SpeechToText(Protocol):
    @property
    def model_id(self) -> str:
        """Model identifier recorded in the conversation metadata."""
        ...

    async def transcribe(self, audio: Audio) -> Transcript:
        """What was said; empty for silence or no audio. Raises `SpeechError`."""
        ...

    async def check_ready(self) -> None:
        """Startup check: load the model now; raises `SpeechModelUnavailableError` with the fix."""
        ...


class RecordingToText(Protocol):
    """A recogniser that takes encoded recordings (the web demo's microphone clips)."""

    @property
    def model_id(self) -> str: ...

    async def transcribe_file(self, recording: RecordedAudio) -> Transcript:
        """What was said; empty for silence. Raises `SpeechError`."""
        ...


class TextToSpeech(Protocol):
    @property
    def model_id(self) -> str: ...

    async def synthesize(self, text: str, language: str | None = None) -> Audio:
        """The reply spoken in the voice for `language` (default voice if None or unknown);
        empty audio for blank text. Raises `SpeechError`."""
        ...

    async def check_ready(self) -> None:
        """Startup check: load the model and voices now; raises `SpeechModelUnavailableError`."""
        ...
