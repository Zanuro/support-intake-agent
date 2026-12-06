"""VoiceChannel: push-to-talk in the terminal (ADR-D).

Enter starts recording, Enter again stops it; the recording goes through speech-to-text and the
transcript is printed. Replies are printed and spoken. No agent logic: the session runner decides
what to say, this channel only hears and speaks.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TextIO

from intake_agent.agent import Line, line
from intake_agent.audio import AudioError, AudioIO
from intake_agent.channels.port import ChannelClosedError, ChannelProblem, EndOfInput, Utterance
from intake_agent.channels.spoken import speakable
from intake_agent.domain.language import DEFAULT_LANGUAGE
from intake_agent.domain.record import ChannelKind, ErrorStage, SttInfo
from intake_agent.speech import Audio, SpeechError, SpeechToText, TextToSpeech, Transcript

log = logging.getLogger("intake_agent.voice")

TALK_CUE = "🎙  Press Enter to talk… Enter again to stop (or type your answer)"
RECORDING_CUE = "🔴 Recording… press Enter to stop"
TRANSCRIBING = "… transcribing"
THINKING = "… thinking"
CUSTOMER_PREFIX = "you> "
AGENT_PREFIX = "agent> "
# The channel's own lines, in English; said in the conversation language (agent/messages.py).
DIDNT_CATCH = line(Line.DIDNT_CATCH, DEFAULT_LANGUAGE)
OFFER_TYPING = line(Line.OFFER_TYPING, DEFAULT_LANGUAGE)
CANNOT_HEAR = line(Line.CANNOT_HEAR, DEFAULT_LANGUAGE)
VOICE_UNAVAILABLE = line(Line.VOICE_UNAVAILABLE, DEFAULT_LANGUAGE)
EMPTY_TRANSCRIPT = "empty_transcript"
LOW_CONFIDENCE = "low_confidence"


@dataclass(frozen=True)
class VoiceOptions:
    max_record_s: float = 30.0
    misses_before_typing: int = 2  # from this many misses in a row, suggest typing instead


class VoiceChannel:
    def __init__(
        self,
        *,
        stt: SpeechToText,
        tts: TextToSpeech,
        audio: AudioIO,
        read_line: Callable[[], Awaitable[str]],
        output: TextIO,
        options: VoiceOptions,
    ) -> None:
        self._stt = stt
        self._tts = tts
        self._audio = audio
        self._read_line = read_line
        self._output = output
        self._options = options
        self._problems: list[ChannelProblem] = []
        # The conversation language the session last replied in (it decides, PRD 003): replies
        # and the channel's own lines are spoken with that language's voice.
        self._language: str = DEFAULT_LANGUAGE
        self._pending_line: asyncio.Future[str] | None = None

    @property
    def kind(self) -> ChannelKind:
        return ChannelKind.VOICE

    @property
    def models(self) -> dict[str, str]:
        return {"stt": self._stt.model_id, "tts": self._tts.model_id}

    async def receive(self) -> Utterance | EndOfInput:
        """The customer's next utterance, spoken or typed; asks again until it is understood."""
        misses = 0
        while True:
            self._write(f"{TALK_CUE}\n")
            entered = await self._next_line()
            if not entered:  # end of input (Ctrl-D)
                return EndOfInput()
            if typed := entered.strip():  # typing works too (and is the fallback when speech fails)
                return Utterance(text=typed)
            try:
                heard = await self._listen()
            except AudioError as exc:  # no sound from the microphone: typing still works
                self._problem(ErrorStage.AUDIO, exc.kind, str(exc))
                self._write(f"({exc})\n")
                await self._say(line(Line.CANNOT_HEAR, self._language))
                continue
            if heard is not None:
                return heard
            misses += 1
            typing_hint = misses >= self._options.misses_before_typing
            await self._say(
                line(Line.OFFER_TYPING if typing_hint else Line.DIDNT_CATCH, self._language)
            )

    async def send(self, text: str, language: str | None = None) -> None:
        """Print the reply as written and speak it in `language` (None: the last one) with ids
        and email addresses spelled out (see `speakable`)."""
        if language is not None:
            self._language = language
        await self._say(text)

    async def _listen(self) -> Utterance | EndOfInput | None:
        """Record and recognise one utterance; None (problem noted) when it wasn't understood.
        Raises `AudioError` when nothing could be recorded."""
        with _timed("recording"):
            recording = await self._record()
        if recording is None:  # a file-driven source ran out
            return EndOfInput()
        self._write(f"{TRANSCRIBING}\n")
        with _timed("stt", f"for {round(recording.duration_s * 1000)} ms of audio"):
            transcript = await self._transcribe(recording)
        if transcript is None:
            return None
        self._write(f"{CUSTOMER_PREFIX}{transcript.text}\n{THINKING}\n")
        return Utterance(text=transcript.text, stt=_stt_info(transcript, recording))

    def take_problems(self) -> list[ChannelProblem]:
        problems, self._problems = self._problems, []
        return problems

    async def _transcribe(self, recording: Audio) -> Transcript | None:
        """What was said, or None (problem noted) when it can't be trusted."""
        try:
            transcript = await self._stt.transcribe(recording)
        except SpeechError as exc:
            self._problem(ErrorStage.STT, exc.kind, str(exc))
            return None
        if unclear := _unclear(transcript):  # ordinary: the customer is asked to repeat
            self._problem(ErrorStage.STT, *unclear, failure=False)
            return None
        return transcript

    async def _say(self, text: str) -> None:
        """Print, then speak; if the voice fails, the printed reply is enough to go on."""
        self._write(f"{AGENT_PREFIX}{text}\n")
        try:
            with _timed("tts"):
                spoken = await self._tts.synthesize(speakable(text, self._language), self._language)
        except SpeechError as exc:
            self._problem(ErrorStage.TTS, exc.kind, str(exc))
            self._write(f"{line(Line.VOICE_UNAVAILABLE, self._language)}\n")
            return
        try:
            with _timed("playback", f"for {round(spoken.duration_s * 1000)} ms of audio"):
                await self._audio.play(spoken)
        except AudioError as exc:
            self._problem(ErrorStage.AUDIO, exc.kind, str(exc))
            self._write(f"{line(Line.VOICE_UNAVAILABLE, self._language)}\n")

    def _problem(self, stage: ErrorStage, kind: str, message: str, *, failure: bool = True) -> None:
        self._problems.append(
            ChannelProblem(stage=stage, kind=kind, message=message, failure=failure)
        )

    async def _record(self) -> Audio | None:
        """Record until Enter is pressed again, or at most `max_record_s`."""
        stop = asyncio.Event()
        recording = asyncio.create_task(self._audio.record(stop))
        pressed = self._press()
        self._write(f"{RECORDING_CUE}\n")
        try:
            done, _ = await asyncio.wait(
                {recording, pressed},
                timeout=self._options.max_record_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                self._write(f"(stopped at the {self._options.max_record_s:g} s limit)\n")
            stop.set()
            return await recording
        finally:
            recording.cancel()  # Ctrl-C: stop the microphone (no-op once the recording is done)
            if pressed.done():
                self._pending_line = None

    def _press(self) -> asyncio.Future[str]:
        """The keyboard read in progress, or a new one. A read that is still waiting (recording
        ended by the length limit) is kept for the next prompt: a terminal reader thread can't
        be cancelled and would otherwise swallow the next line typed."""
        if self._pending_line is None:
            self._pending_line = asyncio.ensure_future(self._read_line())
        return self._pending_line

    async def _next_line(self) -> str:
        line = await self._press()
        self._pending_line = None
        return line

    def _write(self, text: str) -> None:
        try:
            self._output.write(text)
            self._output.flush()
        except (BrokenPipeError, ValueError) as exc:  # ValueError: the stream was closed
            raise ChannelClosedError(f"the output is closed ({type(exc).__name__})") from exc


async def press_enter() -> str:
    """The push-to-talk key for a file-driven audio source: no keyboard needed."""
    return "\n"


@contextmanager
def _timed(stage: str, detail: str = "") -> Generator[None]:
    """Log how long a voice stage took (INFO; numbers only, never customer words)."""
    started = time.perf_counter()
    try:
        yield
    finally:
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        log.info("voice %s %d ms %s", stage, elapsed_ms, detail)


def _unclear(transcript: Transcript) -> tuple[str, str] | None:
    """(kind, message) when the transcript can't be trusted; the message names no words."""
    if transcript.is_empty:
        return EMPTY_TRANSCRIPT, f"no words heard in {transcript.duration_s:.1f} s of audio"
    if transcript.low_confidence:
        return LOW_CONFIDENCE, f"confidence {transcript.confidence:.2f} is below the minimum"
    return None


def _stt_info(transcript: Transcript, recording: Audio) -> SttInfo:
    return SttInfo(
        confidence=transcript.confidence,
        language=transcript.language,
        audio_ms=round(recording.duration_s * 1000),
    )
