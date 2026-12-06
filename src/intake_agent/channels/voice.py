"""VoiceChannel: push-to-talk in the terminal (ADR-D).

Enter starts recording, Enter again stops it; the recording goes through speech-to-text and the
transcript is printed. Replies are printed and spoken. No agent logic: the session runner decides
what to say, this channel only hears and speaks.

TASK-032: a reply is spoken sentence by sentence, the next one synthesised while the one before
plays (the customer hears the first sentence sooner). With `barge_in` (a microphone, not WAV
files), pressing Enter (or typing a line) while the agent speaks stops the playback at once and
starts the customer's turn; the cut is recorded as an ordinary recovery (`reply_interrupted`).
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
from intake_agent.channels.spoken import sentences, speakable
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
DEVICE_FALLBACK = "device_fallback"
REPLY_INTERRUPTED = "reply_interrupted"


@dataclass(frozen=True)
class VoiceOptions:
    max_record_s: float = 30.0
    misses_before_typing: int = 2  # from this many misses in a row, suggest typing instead
    barge_in: bool = False  # a key press while the agent speaks stops it (needs a keyboard)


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
        # The customer cut a reply short (barge-in): the rest of this turn is shown, not spoken.
        self._cut_off = False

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
            self._cut_off = False
            if not self._key_pressed():  # after a barge-in the customer is already talking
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
        if transcript.device_fallback is not None:  # heard on cpu: the GPU failed (TASK-032)
            self._problem(ErrorStage.STT, DEVICE_FALLBACK, transcript.device_fallback)
        if unclear := _unclear(transcript):  # ordinary: the customer is asked to repeat
            self._problem(ErrorStage.STT, *unclear, failure=False)
            return None
        return transcript

    async def _say(self, text: str) -> None:
        """Print, then speak sentence by sentence, synthesising the next sentence while one plays.
        If the voice fails, the printed reply is enough to go on; after a barge-in, nothing more
        is spoken until the customer's turn."""
        self._write(f"{AGENT_PREFIX}{text}\n")
        parts = sentences(speakable(text, self._language))
        if self._cut_off or not parts:
            return
        started = time.perf_counter()
        upcoming = asyncio.create_task(self._synthesize(parts[0]))
        try:
            for index in range(len(parts)):
                spoken = await upcoming
                if index + 1 < len(parts):
                    upcoming = asyncio.create_task(self._synthesize(parts[index + 1]))
                if index == 0:
                    log.info("voice first-audio %d ms", _ms_since(started))
                if not await self._play(spoken):
                    self._note_cut_off(started, index, len(parts))
                    return
        except SpeechError as exc:
            self._problem(ErrorStage.TTS, exc.kind, str(exc))
            self._write(f"{line(Line.VOICE_UNAVAILABLE, self._language)}\n")
        except AudioError as exc:
            self._problem(ErrorStage.AUDIO, exc.kind, str(exc))
            self._write(f"{line(Line.VOICE_UNAVAILABLE, self._language)}\n")
        finally:
            _discard(upcoming)

    async def _synthesize(self, sentence: str) -> Audio:
        with _timed("tts", f"for {len(sentence)} characters"):
            return await self._tts.synthesize(sentence, self._language)

    async def _play(self, spoken: Audio) -> bool:
        """Play one sentence; False when the customer pressed a key meanwhile (barge-in)."""
        with _timed("playback", f"for {round(spoken.duration_s * 1000)} ms of audio"):
            if not self._options.barge_in:
                return await self._audio.play(spoken)
            stop = asyncio.Event()
            playing = asyncio.create_task(self._audio.play(spoken, stop))
            try:
                done, _ = await asyncio.wait(
                    {playing, self._press()}, return_when=asyncio.FIRST_COMPLETED
                )
                if playing not in done:
                    stop.set()
                return await playing and playing in done
            finally:
                playing.cancel()  # Ctrl-C: stop the speaker (no-op once playback is done)

    def _note_cut_off(self, started: float, index: int, count: int) -> None:
        """The customer started their turn while the agent spoke: say so in `errors[]` (an
        ordinary recovery; numbers only, never words)."""
        self._cut_off = True
        self._problem(
            ErrorStage.AUDIO,
            REPLY_INTERRUPTED,
            f"the customer started talking {_ms_since(started) / 1000:.1f} s into the reply, "
            f"during sentence {index + 1} of {count}; the rest was shown, not spoken",
            failure=False,
        )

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

    def _key_pressed(self) -> bool:
        """A line was already entered (Enter during playback) and waits to be used."""
        return self._pending_line is not None and self._pending_line.done()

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


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _discard(task: asyncio.Task[Audio]) -> None:
    """A sentence synthesised for nothing (barge-in, failure): cancel it, or collect its outcome
    so an error inside it is never reported as unhandled."""
    if not task.done():
        task.cancel()
    elif not task.cancelled():
        task.exception()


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
