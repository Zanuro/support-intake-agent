"""SpeechToText on an OpenAI-compatible `/audio/transcriptions` endpoint (PRD 002 ADR-J): Groq's
`whisper-large-v3-turbo` by default, the same model family as the local faster-whisper.

`response_format=verbose_json` returns the language and per-segment `avg_logprob` /
`no_speech_prob`, so the confidence is built exactly as for local Whisper (`build_transcript`).
Every vendor failure becomes a `SpeechError` kind; the key goes only into the Authorization header.
"""

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from intake_agent.redaction import redact
from intake_agent.speech.audio import wav_bytes
from intake_agent.speech.languages import language_code
from intake_agent.speech.port import (
    Audio,
    InvalidAudioError,
    RecordedAudio,
    SpeechError,
    SpeechModelUnavailableError,
    Transcript,
    TranscriptionFailedError,
)
from intake_agent.speech.transcripts import Segment, build_transcript

VERBOSE_JSON = "verbose_json"
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
# The request itself can't be used: not audio, an unsupported format, too large.
INVALID_AUDIO_STATUSES = (400, 413, 415, 422)
MAX_ERROR_CHARS = 300
MAX_LISTED_MODELS = 20
WAV_FILENAME = "speech.wav"
WAV_CONTENT_TYPE = "audio/wav"


class _ErrorDetail(BaseModel):
    message: str = ""


class _ErrorBody(BaseModel):
    error: _ErrorDetail


class _Segment(BaseModel):
    start: float
    end: float
    text: str
    avg_logprob: float
    no_speech_prob: float


class _ListedModel(BaseModel):
    id: str


class _ModelListing(BaseModel):
    data: list[_ListedModel]


class _Transcription(BaseModel):
    text: str
    language: str
    duration: float
    segments: list[_Segment] = []


class OpenAICompatibleSpeechToText:
    def __init__(
        self,
        client: httpx.AsyncClient,
        model: str,
        *,
        api_key: SecretStr | None = None,
        min_confidence: float,
        provider: str = "openai_compatible",
    ) -> None:
        self._client = client
        self._model = model
        self._api_key = api_key
        self._min_confidence = min_confidence
        self._provider = provider

    @property
    def model_id(self) -> str:
        return f"{self._provider}:{self._model}"

    async def check_ready(self) -> None:
        """Startup check: the endpoint answers, accepts the key and serves the model."""
        try:
            response = await self._client.get("models", headers=self._headers())
        except httpx.TransportError as exc:  # timeouts included
            raise SpeechModelUnavailableError(
                self._redact(f"{self._base_url} is not reachable ({exc})")
            ) from exc
        if not response.is_success:
            raise self._status_error(response)
        try:
            served = sorted(m.id for m in _ModelListing.model_validate_json(response.content).data)
        except ValidationError as exc:
            raise SpeechModelUnavailableError(
                self._redact(f"unreadable model list from {self._base_url}: {exc}")
            ) from exc
        if self._model not in served:
            shown = ", ".join(served[:MAX_LISTED_MODELS]) or "none"
            raise SpeechModelUnavailableError(
                f"Speech model {self._model} is not served by {self._base_url}. Fix: set "
                f"INTAKE_STT_HOSTED_MODEL to one of: {shown}"
            )

    async def transcribe(self, audio: Audio) -> Transcript:
        """The `SpeechToText` port: PCM audio, uploaded as a WAV file."""
        return await self.transcribe_file(
            RecordedAudio(
                data=wav_bytes(audio), content_type=WAV_CONTENT_TYPE, filename=WAV_FILENAME
            )
        )

    async def transcribe_file(self, recording: RecordedAudio) -> Transcript:
        response = await self._send(recording)
        if not response.is_success:
            raise self._status_error(response)
        try:
            heard = _Transcription.model_validate_json(response.content)
        except ValidationError as exc:
            raise TranscriptionFailedError(
                self._redact(f"unreadable answer from {self._base_url}: {exc}")
            ) from exc
        segments = [
            Segment(s.text, s.start, s.end, s.avg_logprob, s.no_speech_prob) for s in heard.segments
        ] or [_whole(heard)]
        return build_transcript(
            segments,
            language=language_code(heard.language),
            duration_s=heard.duration,
            min_confidence=self._min_confidence,
        )

    async def _send(self, recording: RecordedAudio) -> httpx.Response:
        """One upload; transport failures → `TranscriptionFailedError` (this utterance failed,
        the customer can say it again or type)."""
        try:
            return await self._client.post(
                "audio/transcriptions",
                data={"model": self._model, "response_format": VERBOSE_JSON},
                files={"file": (recording.filename, recording.data, recording.content_type)},
                headers=self._headers(),
            )
        except httpx.TimeoutException as exc:
            raise TranscriptionFailedError(
                f"no transcription from {self._base_url} in time ({type(exc).__name__})"
            ) from exc
        except httpx.TransportError as exc:
            raise TranscriptionFailedError(
                self._redact(f"{self._base_url} is not reachable ({exc})")
            ) from exc

    def _status_error(self, response: httpx.Response) -> SpeechError:
        status = response.status_code
        if status in (HTTP_UNAUTHORIZED, HTTP_FORBIDDEN):  # the server's words may quote the key
            return SpeechModelUnavailableError(
                f"{self._base_url} rejected the API key for speech recognition (HTTP {status}). "
                "Fix: set INTAKE_LLM_API_KEY to a valid key for this endpoint."
            )
        detail = self._redact(f"HTTP {status}: {_error_message(response)[:MAX_ERROR_CHARS]}")
        if status == HTTP_NOT_FOUND:
            return SpeechModelUnavailableError(
                f"Speech model {self._model} is not available at {self._base_url} ({detail}). "
                "Fix: set INTAKE_STT_HOSTED_MODEL to a model this endpoint serves."
            )
        if status in INVALID_AUDIO_STATUSES:
            return InvalidAudioError(f"{self._base_url} could not use the recording ({detail})")
        return TranscriptionFailedError(  # 429 (rate limited), 5xx: this utterance failed
            f"Speech recognition ({self.model_id}) failed ({detail})"
        )

    def _redact(self, text: str) -> str:
        return redact(text, self._api_key)

    @property
    def _base_url(self) -> str:
        return str(self._client.base_url).rstrip("/")

    def _headers(self) -> dict[str, str]:
        if self._api_key is None:
            return {}
        return {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}


def _whole(heard: _Transcription) -> Segment:
    """No segments came back (an endpoint's leaner verbose_json): the text as one segment with no
    confidence signal, counted as sure (log-probability 0, no-speech 0)."""
    return Segment(heard.text, 0.0, heard.duration, avg_logprob=0.0, no_speech_prob=0.0)


def _error_message(response: httpx.Response) -> str:
    """The OpenAI-style error message of a failed response, else its raw text."""
    try:
        return _ErrorBody.model_validate_json(response.content).error.message.strip()
    except ValidationError:
        return response.text.strip()
