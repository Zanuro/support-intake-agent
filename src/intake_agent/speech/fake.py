"""Speech Fakes: deterministic stand-ins for tests and offline runs (no models, no audio device)."""

from collections.abc import Sequence

from intake_agent.speech.port import Audio, SpeechError, SpeechModelUnavailableError, Transcript

FAKE_LANGUAGE = "en"
FAKE_CONFIDENCE = 0.95


class FakeSpeechToText:
    """Hears the scripted transcripts in order: a `str` is a confident English transcript of that
    text, a `Transcript` is returned as is, a `SpeechError` is raised. Unscripted: nothing heard.
    Records every audio it receives."""

    model_id = "fake-stt"

    def __init__(
        self,
        script: Sequence[str | Transcript | SpeechError] = (),
        *,
        unavailable: SpeechModelUnavailableError | None = None,
    ) -> None:
        self._script = list(script)
        self._unavailable = unavailable
        self.heard: list[Audio] = []

    async def check_ready(self) -> None:
        if self._unavailable is not None:
            raise self._unavailable

    async def transcribe(self, audio: Audio) -> Transcript:
        self.heard.append(audio)
        if not self._script:
            return Transcript.empty(audio.duration_s)
        scripted = self._script.pop(0)
        if isinstance(scripted, SpeechError):
            raise scripted
        if isinstance(scripted, Transcript):
            return scripted
        return Transcript(
            text=scripted,
            language=FAKE_LANGUAGE,
            duration_s=audio.duration_s,
            confidence=FAKE_CONFIDENCE,
            low_confidence=False,
        )


FAKE_TTS_SAMPLE_RATE = 24_000
FAKE_SPEECH_S = 0.1


class FakeTextToSpeech:
    """Records every (text, language) it is asked to say and returns a short silence; raises the
    scripted `failures` first, one per call."""

    model_id = "fake-tts"

    def __init__(
        self,
        failures: Sequence[SpeechError] = (),
        *,
        unavailable: SpeechModelUnavailableError | None = None,
    ) -> None:
        self._failures = list(failures)
        self._unavailable = unavailable
        self.spoken: list[tuple[str, str | None]] = []

    async def check_ready(self) -> None:
        if self._unavailable is not None:
            raise self._unavailable

    async def synthesize(self, text: str, language: str | None = None) -> Audio:
        self.spoken.append((text, language))
        if self._failures:
            raise self._failures.pop(0)
        samples = round(FAKE_TTS_SAMPLE_RATE * FAKE_SPEECH_S)
        return Audio(pcm=b"\x00\x00" * samples, sample_rate=FAKE_TTS_SAMPLE_RATE)
