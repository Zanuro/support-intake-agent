"""VoiceChannel: push-to-talk in the terminal around the same session runner, with Fakes for the
microphone/speaker (FakeAudio), the recogniser and the voice. No device, no model."""

import asyncio
import io
import logging
import math
import struct

import pytest

from intake_agent.audio import MicrophoneBlockedError, PlaybackFailedError
from intake_agent.audio.fake import FakeAudio
from intake_agent.audio.vad import VadSettings
from intake_agent.channels import ChannelClosedError, EndOfInput, Utterance
from intake_agent.channels.voice import VoiceChannel, VoiceOptions
from intake_agent.domain.record import SttInfo
from intake_agent.speech import (
    Audio,
    SynthesisFailedError,
    Transcript,
    TranscriptionFailedError,
)
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech

SPEECH = Audio(pcm=b"\x10\x00" * 16_000 * 3, sample_rate=16_000)  # 3 s
ENTER = "\n"


class Keys:
    """The keyboard: each read returns the next line; None waits forever (no key pressed);
    after the last line, end of input (Ctrl-D)."""

    def __init__(self, *lines):
        self._lines = list(lines)

    async def __call__(self):
        if not self._lines:
            return ""
        line = self._lines.pop(0)
        if line is None:
            await asyncio.Event().wait()
        return line


def all_said(tts):
    """Everything the voice said, in order (a line is spoken sentence by sentence, TASK-032)."""
    return " ".join(text for text, _ in tts.spoken)


def heard(text, *, confidence=0.9, language="en", low=False):
    return Transcript(
        text=text, language=language, duration_s=3.0, confidence=confidence, low_confidence=low
    )


def make_channel(*, keys, stt=None, tts=None, audio=None, options=None):
    output = io.StringIO()
    channel = VoiceChannel(
        stt=stt or FakeSpeechToText(),
        tts=tts or FakeTextToSpeech(),
        audio=audio or FakeAudio([SPEECH]),
        read_line=keys,
        output=output,
        options=options or VoiceOptions(),
    )
    return channel, output


async def receive(channel):
    return await asyncio.wait_for(channel.receive(), timeout=5)


async def test_enter_records_until_enter_again_and_returns_what_was_heard_with_its_details():
    stt = FakeSpeechToText([heard("My order is NG482913.", confidence=0.81)])
    channel, output = make_channel(keys=Keys(ENTER, ENTER), stt=stt)

    said = await receive(channel)

    assert said == Utterance(
        text="My order is NG482913.",
        stt=SttInfo(confidence=0.81, language="en", audio_ms=3000),
    )
    assert stt.heard == [SPEECH]
    shown = output.getvalue()
    assert "Press Enter to talk" in shown
    assert "Recording" in shown.split("Press Enter to talk")[1]  # the cue that it is listening
    assert "thinking" in shown.split("you> My order is NG482913.")[1]  # the reply is coming
    assert "you> My order is NG482913." in shown


async def test_a_typed_line_instead_of_enter_is_taken_as_the_answer_without_recording():
    stt = FakeSpeechToText()
    audio = FakeAudio([SPEECH])
    channel, _ = make_channel(keys=Keys("NG-482913\n"), stt=stt, audio=audio)

    said = await receive(channel)

    assert said == Utterance(text="NG-482913")  # no recognition details: it was typed
    assert stt.heard == []


async def test_end_of_input_at_the_prompt_means_the_customer_left():
    audio = FakeAudio([SPEECH])
    channel, _ = make_channel(keys=Keys(), audio=audio)  # Ctrl-D straight away

    assert await receive(channel) == EndOfInput()


async def test_hearing_nothing_asks_the_customer_to_say_it_again_and_records_the_problem():
    stt = FakeSpeechToText([Transcript.empty(3.0), heard("yes")])
    tts = FakeTextToSpeech()
    audio = FakeAudio([SPEECH, SPEECH])
    channel, output = make_channel(
        keys=Keys(ENTER, ENTER, ENTER, ENTER), stt=stt, tts=tts, audio=audio
    )

    said = await receive(channel)

    assert said.text == "yes"
    asked_again = all_said(tts)
    assert asked_again == "Sorry, I didn't catch that. Please press Enter and say it again."
    assert asked_again in output.getvalue()  # shown as well as said
    assert [(p.stage, p.kind) for p in channel.take_problems()] == [("stt", "empty_transcript")]
    assert channel.take_problems() == []  # each problem is handed over once


async def test_a_doubtful_transcript_is_not_trusted_and_the_customer_is_asked_again():
    doubtful = heard("my order is and gee for", confidence=0.22, low=True)
    stt = FakeSpeechToText([doubtful, heard("My order is NG482913.")])
    tts = FakeTextToSpeech()
    audio = FakeAudio([SPEECH, SPEECH])
    channel, _ = make_channel(keys=Keys(*[ENTER] * 4), stt=stt, tts=tts, audio=audio)

    said = await receive(channel)

    assert said.text == "My order is NG482913."
    assert "didn't catch that" in tts.spoken[0][0]
    [problem] = channel.take_problems()
    assert (problem.stage, problem.kind) == ("stt", "low_confidence")
    assert "0.22" in problem.message


async def test_recognition_moving_from_the_gpu_to_cpu_is_recorded_and_the_words_are_used():
    moved = heard("yes").model_copy(
        update={"device_fallback": "Whisper recognition on mps failed (MPS kernel failed)"}
    )
    channel, _ = make_channel(keys=Keys(ENTER, ENTER), stt=FakeSpeechToText([moved]))

    said = await receive(channel)

    assert said.text == "yes"
    assert [(p.stage, p.kind, p.failure) for p in channel.take_problems()] == [
        ("stt", "device_fallback", True)
    ]


async def test_a_recogniser_failure_asks_again_and_records_its_kind():
    stt = FakeSpeechToText([TranscriptionFailedError("decoder crashed"), heard("yes")])
    tts = FakeTextToSpeech()
    audio = FakeAudio([SPEECH, SPEECH])
    channel, output = make_channel(keys=Keys(*[ENTER] * 4), stt=stt, tts=tts, audio=audio)

    said = await receive(channel)

    assert said.text == "yes"
    assert "didn't catch that" in tts.spoken[0][0]
    assert [(p.stage, p.kind, p.message) for p in channel.take_problems()] == [
        ("stt", "transcription_failed", "decoder crashed")
    ]
    assert "Traceback" not in output.getvalue()


async def test_after_repeated_misses_the_customer_is_offered_typing_and_can_type():
    stt = FakeSpeechToText([Transcript.empty(3.0), Transcript.empty(3.0)])
    tts = FakeTextToSpeech()
    audio = FakeAudio([SPEECH, SPEECH])
    keys = Keys(*[ENTER] * 4, "NG-482913\n")
    channel, _ = make_channel(keys=keys, stt=stt, tts=tts, audio=audio)

    said = await receive(channel)

    first, second = all_said(tts).split(" Sorry, ")
    assert "didn't catch that" in first and "type" not in first
    assert "type" in second
    assert said == Utterance(text="NG-482913")


async def test_a_reply_is_printed_as_written_and_spoken_with_ids_spelled_out():
    tts = FakeTextToSpeech()
    audio = FakeAudio()
    channel, output = make_channel(keys=Keys(), tts=tts, audio=audio)

    await asyncio.wait_for(channel.send("Order NG-482913, is that right?"), timeout=5)

    assert "agent> Order NG-482913, is that right?" in output.getvalue()
    assert [text for text, _ in tts.spoken] == ["Order N G, 4 8 2 9 1 3, is that right?"]
    assert len(audio.played) == 1


async def test_replies_are_spoken_in_the_language_the_session_decided_not_the_raw_guess():
    stt = FakeSpeechToText([heard("ok", language="en")])  # Whisper's guess on a short turn
    tts = FakeTextToSpeech()
    channel, _ = make_channel(keys=Keys(ENTER, ENTER), stt=stt, tts=tts)

    await asyncio.wait_for(channel.send("Gracias.", "es"), timeout=5)
    await receive(channel)
    await asyncio.wait_for(channel.send("¿Qué tan urgente es?", "es"), timeout=5)
    await asyncio.wait_for(channel.send("De acuerdo."), timeout=5)  # no language: unchanged

    assert tts.spoken == [("Gracias.", "es"), ("¿Qué tan urgente es?", "es"), ("De acuerdo.", "es")]


async def test_the_channel_asks_again_in_the_conversation_language():
    stt = FakeSpeechToText([Transcript.empty(3.0), Transcript.empty(3.0)])
    tts = FakeTextToSpeech()
    audio = FakeAudio([SPEECH, SPEECH])
    keys = Keys(*[ENTER] * 4, "NG-482913\n")
    channel, output = make_channel(keys=keys, stt=stt, tts=tts, audio=audio)

    await asyncio.wait_for(channel.send("Gracias.", "pt"), timeout=5)
    await receive(channel)

    assert {language for _, language in tts.spoken} == {"pt"}
    first, second = all_said(tts).removeprefix("Gracias. ").split(" Desculpe, ")
    assert first == "Desculpe, não entendi. Aperte Enter e diga de novo."
    assert second.startswith("ainda não entendi.")
    assert "Desculpe, não entendi." in output.getvalue()


async def test_ids_are_spelled_out_in_a_spanish_reply_too():
    tts = FakeTextToSpeech()
    channel, _ = make_channel(keys=Keys(), tts=tts)

    await asyncio.wait_for(channel.send("Su número de ticket es TKT-7K4Q2M.", "es"), timeout=5)

    assert tts.spoken == [("Su número de ticket es T K T, 7 K 4 Q 2 M.", "es")]


async def test_an_email_in_the_read_back_is_spelled_with_the_conversation_language_words():
    tts = FakeTextToSpeech()
    channel, output = make_channel(keys=Keys(), tts=tts)

    await asyncio.wait_for(channel.send("Correo: ana@correo.es.", "es"), timeout=5)

    assert "agent> Correo: ana@correo.es." in output.getvalue()  # the screen shows it as written
    assert tts.spoken == [("Correo: A, N, A; arroba; C, O, R, R, E, O; punto; es.", "es")]


async def test_when_the_voice_fails_the_reply_stays_on_screen_and_the_problem_is_recorded():
    tts = FakeTextToSpeech(failures=[SynthesisFailedError("phonemiser crashed")])
    audio = FakeAudio()
    channel, output = make_channel(keys=Keys(), tts=tts, audio=audio)

    await asyncio.wait_for(channel.send("How urgent is it?"), timeout=5)

    shown = output.getvalue()
    assert "agent> How urgent is it?" in shown
    assert "voice" in shown.split("How urgent is it?")[1]  # a note that it is text only
    assert audio.played == []
    assert [(p.stage, p.kind, p.message) for p in channel.take_problems()] == [
        ("tts", "synthesis_failed", "phonemiser crashed")
    ]


async def test_when_playback_fails_the_reply_stays_on_screen_and_the_problem_is_recorded():
    audio = FakeAudio(play_failures=[PlaybackFailedError("output device disappeared")])
    channel, output = make_channel(keys=Keys(), audio=audio)

    await asyncio.wait_for(channel.send("How urgent is it?"), timeout=5)

    assert "agent> How urgent is it?" in output.getvalue()
    assert [(p.stage, p.kind, p.message) for p in channel.take_problems()] == [
        ("audio", "playback_failed", "output device disappeared")
    ]


async def test_a_blocked_microphone_shows_the_fix_and_offers_typing():
    blocked = MicrophoneBlockedError("macOS is blocking the microphone. Fix: allow the terminal")
    tts = FakeTextToSpeech()
    audio = FakeAudio([blocked])
    channel, output = make_channel(keys=Keys(ENTER, ENTER, "NG-482913\n"), tts=tts, audio=audio)

    said = await receive(channel)

    assert said == Utterance(text="NG-482913")
    assert "allow the terminal" in output.getvalue()  # the fix, on screen
    asked = all_said(tts)
    assert asked.count("Sorry") == 1 and "type" in asked  # one apology, not two
    assert [(p.stage, p.kind) for p in channel.take_problems()] == [("audio", "mic_blocked")]


async def test_recording_stops_by_itself_at_the_maximum_length():
    stt = FakeSpeechToText([heard("and then it rained for a week")])
    options = VoiceOptions(max_record_s=0.05)
    channel, output = make_channel(keys=Keys(ENTER, None), stt=stt, options=options)

    said = await receive(channel)  # Enter is never pressed again

    assert said.text == "and then it rained for a week"
    assert "limit" in output.getvalue()


def test_the_channel_names_its_speech_models_for_the_record():
    channel, _ = make_channel(keys=Keys())

    assert channel.models == {"stt": "fake-stt", "tts": "fake-tts"}


class ClosedOutput(io.StringIO):
    def write(self, text):
        raise BrokenPipeError


async def test_a_closed_terminal_output_means_the_customer_can_no_longer_be_reached():
    channel = VoiceChannel(
        stt=FakeSpeechToText(),
        tts=FakeTextToSpeech(),
        audio=FakeAudio(),
        read_line=Keys(),
        output=ClosedOutput(),
        options=VoiceOptions(),
    )

    with pytest.raises(ChannelClosedError):
        await asyncio.wait_for(channel.send("Hello"), timeout=5)


async def test_when_the_audio_source_runs_out_the_customer_has_left():
    channel, _ = make_channel(keys=Keys(ENTER, ENTER), audio=FakeAudio([]))  # no more recordings

    assert await receive(channel) == EndOfInput()


async def test_each_voice_stage_logs_how_long_it_took_without_customer_words(caplog):
    caplog.set_level(logging.INFO, logger="intake_agent")
    stt = FakeSpeechToText([heard("My name is Jane Doe")])
    channel, _ = make_channel(keys=Keys(ENTER, ENTER), stt=stt)

    await receive(channel)
    await asyncio.wait_for(channel.send("Thanks Jane"), timeout=5)

    logged = " | ".join(r.getMessage() for r in caplog.records)
    for stage in ("recording", "stt", "tts", "playback"):
        assert f"{stage} " in logged and " ms" in logged
    assert "Jane" not in logged


class RecordingAudio(FakeAudio):
    """Signals when it starts recording, and whether its recording was cancelled."""

    def __init__(self):
        super().__init__([SPEECH])
        self.started = asyncio.Event()
        self.cancelled = False

    async def record(self, stop, on_block=None):
        self.started.set()
        try:
            return await super().record(stop, on_block)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def test_ctrl_c_while_recording_stops_the_recording_and_ends_the_turn():
    audio = RecordingAudio()
    channel, _ = make_channel(keys=Keys(ENTER, None), audio=audio)
    turn = asyncio.create_task(channel.receive())
    await asyncio.wait_for(audio.started.wait(), timeout=5)

    turn.cancel()  # what asyncio.run does on Ctrl-C
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(turn, timeout=5)
    await asyncio.sleep(0)  # let the recording task see its cancellation

    assert audio.cancelled


async def test_unclear_speech_is_an_ordinary_recovery_but_a_recogniser_crash_is_a_failure():
    stt = FakeSpeechToText([Transcript.empty(3.0), TranscriptionFailedError("crash"), heard("ok")])
    channel, _ = make_channel(keys=Keys(*[ENTER] * 6), stt=stt, audio=FakeAudio([SPEECH] * 3))

    await receive(channel)

    assert [(p.kind, p.failure) for p in channel.take_problems()] == [
        ("empty_transcript", False),
        ("transcription_failed", True),
    ]


class TerminalKeys:
    """Like reading a real terminal on a reader thread: a read that was started takes the next
    line typed, even if nobody waits for it any more."""

    def __init__(self):
        self._reads = []
        self._typed = []

    def __call__(self):
        read = asyncio.get_running_loop().create_future()
        self._reads.append(read)
        self._deliver()
        return read

    def type(self, line):
        self._typed.append(line)
        self._deliver()

    def _deliver(self):
        while self._reads and self._typed:
            read, line = self._reads.pop(0), self._typed.pop(0)
            if not read.done():  # a read nobody waits for swallows the line
                read.set_result(line)


async def test_after_the_length_limit_the_next_line_typed_is_not_lost():
    keys = TerminalKeys()
    stt = FakeSpeechToText([heard("a very long story")])
    options = VoiceOptions(max_record_s=0.05)
    channel, _ = make_channel(keys=keys, stt=stt, options=options)

    keys.type(ENTER)
    await receive(channel)  # stopped by the limit: Enter was never pressed to stop
    keys.type("NG-482913\n")
    said = await receive(channel)

    assert said == Utterance(text="NG-482913")


# --- sentence by sentence, barge-in (TASK-032) --------------------------------------------------


class Timeline:
    """One list of what happened, in order, shared by the voice and the speaker below."""

    def __init__(self):
        self.events = []


class LoggingVoice(FakeTextToSpeech):
    def __init__(self, timeline, failures=()):
        super().__init__(failures)
        self._timeline = timeline

    async def synthesize(self, text, language=None):
        self._timeline.events.append(f"synth {text}")
        await asyncio.sleep(0.01)  # synthesis takes a moment
        return await super().synthesize(text, language)


class LoggingSpeaker(FakeAudio):
    def __init__(self, timeline, *, play_s=0.05, recordings=()):
        super().__init__(recordings, play_s=play_s)
        self._timeline = timeline

    async def play(self, audio, stop=None):
        self._timeline.events.append("play start")
        finished = await super().play(audio, stop)
        self._timeline.events.append("play end" if finished else "play stopped")
        return finished


async def test_a_reply_is_spoken_sentence_by_sentence_the_next_made_while_one_plays():
    timeline = Timeline()
    tts, audio = LoggingVoice(timeline), LoggingSpeaker(timeline)
    channel, output = make_channel(keys=Keys(), tts=tts, audio=audio)

    await asyncio.wait_for(channel.send("Thanks, noted. What went wrong?"), timeout=5)

    assert "agent> Thanks, noted. What went wrong?" in output.getvalue()  # printed at once
    assert timeline.events == [
        "synth Thanks, noted.",
        "play start",
        "synth What went wrong?",  # while the first sentence plays
        "play end",
        "play start",
        "play end",
    ]


class FailsOnQuestions(LoggingVoice):
    async def synthesize(self, text, language=None):
        if text.endswith("?"):
            raise SynthesisFailedError("phonemiser crashed")
        return await super().synthesize(text, language)


async def test_when_a_later_sentence_cannot_be_synthesised_the_rest_stays_on_screen():
    timeline = Timeline()
    tts, audio = FailsOnQuestions(timeline), LoggingSpeaker(timeline)
    channel, output = make_channel(keys=Keys(), tts=tts, audio=audio)

    await asyncio.wait_for(channel.send("Thanks, noted. What went wrong?"), timeout=5)

    assert timeline.events.count("play end") == 1  # the first sentence was heard
    assert "voice" in output.getvalue().split("What went wrong?")[1]  # a note: text only now
    assert [(p.stage, p.kind) for p in channel.take_problems()] == [("tts", "synthesis_failed")]


async def test_pressing_enter_while_the_agent_speaks_stops_it_and_starts_recording():
    timeline = Timeline()
    keys = TerminalKeys()
    stt = FakeSpeechToText([heard("it is NG-482913")])
    tts = LoggingVoice(timeline)
    audio = LoggingSpeaker(timeline, play_s=5, recordings=[SPEECH])
    channel, output = make_channel(
        keys=keys, stt=stt, tts=tts, audio=audio, options=VoiceOptions(barge_in=True)
    )

    speaking = asyncio.create_task(channel.send("Could you tell me your order number? Thanks."))
    await asyncio.sleep(0.05)
    keys.type(ENTER)  # barge-in
    await asyncio.wait_for(speaking, timeout=1)  # stopped at once, not after 5 s
    [problem] = channel.take_problems()
    turn = asyncio.create_task(channel.receive())
    await asyncio.sleep(0.01)
    keys.type(ENTER)  # stop recording, as usual
    said = await asyncio.wait_for(turn, timeout=5)

    assert timeline.events[0] == "synth Could you tell me your order number?"
    assert timeline.events.count("play start") == 1  # the rest of the reply is not spoken
    assert "play stopped" in timeline.events
    assert (problem.stage, problem.kind, problem.failure) == ("audio", "reply_interrupted", False)
    assert "Could you" not in problem.message  # numbers only, no words
    assert said.text == "it is NG-482913"
    assert output.getvalue().count("Press Enter to talk") == 0  # it is already listening


async def test_after_a_barge_in_further_replies_of_that_turn_are_shown_but_not_spoken():
    keys = TerminalKeys()
    tts = FakeTextToSpeech()
    audio = FakeAudio([SPEECH], play_s=5)
    channel, output = make_channel(
        keys=keys, tts=tts, audio=audio, options=VoiceOptions(barge_in=True)
    )

    speaking = asyncio.create_task(channel.send("One moment."))
    await asyncio.sleep(0.02)
    keys.type(ENTER)
    await asyncio.wait_for(speaking, timeout=1)
    await asyncio.wait_for(channel.send("Here is more."), timeout=1)

    assert "agent> Here is more." in output.getvalue()
    assert [text for text, _ in tts.spoken] == ["One moment."]


async def test_a_line_typed_while_the_agent_speaks_is_taken_as_the_answer():
    keys = TerminalKeys()
    channel, _ = make_channel(
        keys=keys, audio=FakeAudio(play_s=5), options=VoiceOptions(barge_in=True)
    )

    speaking = asyncio.create_task(channel.send("What is your order number?"))
    await asyncio.sleep(0.02)
    keys.type("NG-482913\n")
    await asyncio.wait_for(speaking, timeout=1)

    assert await receive(channel) == Utterance(text="NG-482913")


async def test_without_barge_in_a_reply_is_always_played_to_the_end():
    audio = FakeAudio([SPEECH], play_s=0.05)
    channel, _ = make_channel(keys=Keys(ENTER, ENTER), audio=audio)  # file-driven: no keyboard

    await asyncio.wait_for(channel.send("What is your order number?"), timeout=5)

    assert audio.stopped == 0
    assert channel.take_problems() == []


# --- hands-free: end of speech found by the detector (TASK-032) ---------------------------------


def synthetic(*parts):
    """16 kHz audio from (kind, seconds) parts: "speech" is a 220 Hz tone, "quiet" is silence."""
    samples = []
    for kind, seconds in parts:
        count = round(seconds * 16_000)
        if kind == "speech":
            samples += [
                round(6000 * math.sin(2 * math.pi * 220 * i / 16_000)) for i in range(count)
            ]
        else:
            samples += [0] * count
    return Audio(pcm=struct.pack(f"<{len(samples)}h", *samples), sample_rate=16_000)


HANDS_FREE = VoiceOptions(hands_free=True, vad=VadSettings(no_speech_s=8.0))
UTTERANCE = synthetic(("quiet", 0.5), ("speech", 1.0), ("quiet", 2.0))
SILENT_LISTEN = synthetic(("quiet", 9.0))


async def test_hands_free_listens_without_enter_and_stops_after_the_silence():
    stt = FakeSpeechToText([heard("my order is NG-482913")])
    channel, output = make_channel(
        keys=Keys(None), stt=stt, audio=FakeAudio([UTTERANCE]), options=HANDS_FREE
    )

    said = await receive(channel)  # no key is ever pressed

    assert said.text == "my order is NG-482913"
    [clip] = stt.heard  # cropped to the speech, with a little margin either side
    assert clip.duration_s == pytest.approx(0.3 + 1.0 + 0.3, abs=0.07)
    shown = output.getvalue()
    assert "Listening" in shown and "Press Enter to talk" not in shown
    assert said.stt.audio_ms == round(clip.duration_s * 1000)


async def test_hands_free_with_nothing_said_listens_again_and_records_the_timeout():
    stt = FakeSpeechToText([heard("yes")])
    audio = FakeAudio([SILENT_LISTEN, UTTERANCE])
    channel, output = make_channel(keys=Keys(None), stt=stt, audio=audio, options=HANDS_FREE)

    said = await receive(channel)

    assert said.text == "yes"
    assert len(stt.heard) == 1  # the silent listen never reached the recogniser
    assert [(p.stage, p.kind, p.failure) for p in channel.take_problems()] == [
        ("audio", "no_speech", False)
    ]
    assert output.getvalue().count("Listening") == 2


async def test_hands_free_pauses_after_repeated_silence_and_waits_for_enter_or_typing():
    keys = TerminalKeys()
    audio = FakeAudio([SILENT_LISTEN, SILENT_LISTEN])
    channel, output = make_channel(keys=keys, audio=audio, options=HANDS_FREE)

    turn = asyncio.create_task(channel.receive())
    for _ in range(100):  # until it has given up listening
        await asyncio.sleep(0.01)
        if "Press Enter to talk" in output.getvalue():
            break
    keys.type("NG-482913\n")
    said = await asyncio.wait_for(turn, timeout=5)

    assert said == Utterance(text="NG-482913")
    assert "paused" in output.getvalue()
    assert [p.kind for p in channel.take_problems()] == ["no_speech", "no_speech"]


async def test_enter_while_listening_hands_free_stops_and_uses_what_was_recorded():
    keys = TerminalKeys()
    stt = FakeSpeechToText([heard("a long story")])
    endless = synthetic(("speech", 20.0))  # the detector would wait for the 30 s limit
    audio = SlowAudio([endless])
    channel, _ = make_channel(keys=keys, stt=stt, audio=audio, options=HANDS_FREE)

    turn = asyncio.create_task(channel.receive())
    await asyncio.sleep(0.05)
    keys.type(ENTER)
    said = await asyncio.wait_for(turn, timeout=5)

    assert said.text == "a long story"
    assert len(stt.heard) == 1


async def test_a_line_typed_while_listening_hands_free_is_the_answer():
    keys = TerminalKeys()
    channel, _ = make_channel(
        keys=keys, audio=SlowAudio([synthetic(("quiet", 20.0))]), options=HANDS_FREE
    )

    turn = asyncio.create_task(channel.receive())
    await asyncio.sleep(0.05)
    keys.type("NG-482913\n")

    assert await asyncio.wait_for(turn, timeout=5) == Utterance(text="NG-482913")


async def test_hands_free_unclear_speech_asks_again_without_mentioning_enter():
    stt = FakeSpeechToText([Transcript.empty(1.6), heard("yes")])
    tts = FakeTextToSpeech()
    audio = FakeAudio([UTTERANCE, UTTERANCE])
    channel, _ = make_channel(keys=Keys(None), stt=stt, tts=tts, audio=audio, options=HANDS_FREE)

    said = await receive(channel)

    assert said.text == "yes"
    assert all_said(tts) == "Sorry, I didn't catch that. Please say it again."


async def test_after_a_barge_in_hands_free_listens_at_once():
    keys = TerminalKeys()
    stt = FakeSpeechToText([heard("yes")])
    audio = FakeAudio([UTTERANCE], play_s=5)
    options = VoiceOptions(hands_free=True, barge_in=True)
    channel, _ = make_channel(keys=keys, stt=stt, audio=audio, options=options)

    speaking = asyncio.create_task(channel.send("Is that all correct?"))
    await asyncio.sleep(0.02)
    keys.type(ENTER)
    await asyncio.wait_for(speaking, timeout=1)
    said = await receive(channel)

    assert said.text == "yes"  # the Enter that cut the reply did not stop the listening too


class SlowAudio(FakeAudio):
    """Hands a recording over at the pace of a real microphone (one 32 ms block per 32 ms)."""

    async def record(self, stop, on_block=None):
        recording = self._recordings.pop(0)
        assert isinstance(recording, Audio)
        for start in range(0, len(recording.pcm), 1024):
            if stop.is_set():
                return Audio(pcm=recording.pcm[:start], sample_rate=16_000)
            if on_block is not None:
                on_block(recording.pcm[start : start + 1024])
            await asyncio.sleep(0.032)
        await stop.wait()
        return recording


async def test_streaming_preview_is_provisional_and_final_audio_is_recognised_again():
    stt = FakeSpeechToText([heard("provisional"), heard("confirmed words")])
    channel, output = make_channel(
        keys=Keys(None),
        stt=stt,
        audio=FakeAudio([synthetic(("speech", 1.6), ("quiet", 1.5))]),
        options=VoiceOptions(hands_free=True, partial_stt=True),
    )
    said = await receive(channel)
    assert said.text == "confirmed words"
    assert "provisional" in output.getvalue()


async def test_headset_speech_interrupts_playback_and_preserves_the_start():
    channel, _ = make_channel(
        keys=Keys(None),
        stt=FakeSpeechToText([heard("wait please")]),
        audio=FakeAudio([UTTERANCE], play_s=5),
        options=VoiceOptions(hands_free=True, barge_in=True, headset=True),
    )
    await asyncio.wait_for(channel.send("Let me read your ticket back."), timeout=1)
    assert (await receive(channel)).text == "wait please"
    assert any(problem.kind == "reply_interrupted" for problem in channel.take_problems())
