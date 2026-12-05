"""Speech Fakes: scriptable stand-ins the voice channel's tests (TASK-008) will drive."""

import pytest

from intake_agent.speech import (
    Audio,
    SpeechModelUnavailableError,
    SpeechToText,
    SynthesisFailedError,
    TextToSpeech,
    Transcript,
    TranscriptionFailedError,
)
from intake_agent.speech.audio import is_silent
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech

UTTERANCE = Audio(pcm=b"\x10\x00" * 1600, sample_rate=16_000)


async def test_fake_stt_hears_the_scripted_transcripts_in_order_and_raises_scripted_errors():
    mumble = Transcript(
        text="uh", language="en", duration_s=0.5, confidence=0.2, low_confidence=True
    )
    stt: SpeechToText = FakeSpeechToText(
        ["My order is NG-123456", mumble, TranscriptionFailedError("model crashed")]
    )

    first = await stt.transcribe(UTTERANCE)
    second = await stt.transcribe(UTTERANCE)
    with pytest.raises(TranscriptionFailedError):
        await stt.transcribe(UTTERANCE)
    after_script = await stt.transcribe(UTTERANCE)

    assert (first.text, first.language, first.low_confidence) == (
        "My order is NG-123456",
        "en",
        False,
    )
    assert first.duration_s == UTTERANCE.duration_s
    assert second == mumble
    assert after_script.is_empty  # nothing more scripted: nothing heard


async def test_fake_tts_records_what_it_was_asked_to_say_and_returns_silence():
    tts = FakeTextToSpeech()
    speaker: TextToSpeech = tts  # implements the port

    audio = await speaker.synthesize("Hola, ¿cuál es su número de pedido?", language="es")

    assert tts.spoken == [("Hola, ¿cuál es su número de pedido?", "es")]
    assert audio.duration_s > 0
    assert is_silent(audio)


async def test_fake_tts_raises_a_scripted_failure_once_then_speaks_again():
    tts = FakeTextToSpeech(failures=[SynthesisFailedError("voice model crashed")])

    with pytest.raises(SynthesisFailedError):
        await tts.synthesize("Thanks.")
    audio = await tts.synthesize("Thanks again.")

    assert tts.spoken == [("Thanks.", None), ("Thanks again.", None)]
    assert audio.duration_s > 0


async def test_fake_stt_startup_check_raises_the_scripted_unavailability():
    stt: SpeechToText = FakeSpeechToText(unavailable=SpeechModelUnavailableError("no weights"))

    with pytest.raises(SpeechModelUnavailableError, match="no weights"):
        await stt.check_ready()
    await FakeSpeechToText().check_ready()  # ready by default


async def test_fake_tts_startup_check_raises_the_scripted_unavailability():
    tts: TextToSpeech = FakeTextToSpeech(unavailable=SpeechModelUnavailableError("no voices"))

    with pytest.raises(SpeechModelUnavailableError, match="no voices"):
        await tts.check_ready()
    await FakeTextToSpeech().check_ready()  # ready by default
