"""Voice wiring: settings pick the audio source; voice startup checks audio and speech first."""

import io

import pytest
from pydantic import ValidationError

from intake_agent.audio.sounddevice_adapter import SoundDeviceAudio
from intake_agent.audio.wav_files import WavFileAudio
from intake_agent.config import Settings
from intake_agent.factory import StartupError, make_audio, open_voice_channel, voice_options
from intake_agent.speech import Audio, SpeechModelUnavailableError
from intake_agent.speech.audio import write_wav


def test_the_microphone_is_used_unless_an_input_folder_is_set(tmp_path):
    assert isinstance(make_audio(Settings()), SoundDeviceAudio)
    assert isinstance(make_audio(Settings(voice_input_dir=tmp_path)), WavFileAudio)


async def test_with_an_output_folder_replies_are_written_there_instead_of_played(tmp_path):
    inputs, replies = tmp_path / "in", tmp_path / "out"
    inputs.mkdir()
    write_wav(inputs / "01.wav", Audio(pcm=b"\x01\x00" * 160, sample_rate=16_000))
    audio = make_audio(Settings(voice_input_dir=inputs, voice_output_dir=replies))

    await audio.check_ready()  # no speaker needed
    await audio.play(Audio(pcm=b"\x02\x00" * 240, sample_rate=24_000))

    assert [p.name for p in replies.iterdir()] == ["reply-001.wav"]


def utterance_folder(tmp_path):
    inputs = tmp_path / "in"
    inputs.mkdir()
    write_wav(inputs / "01.wav", Audio(pcm=b"\x01\x00" * 160, sample_rate=16_000))
    return inputs


async def test_a_speech_model_that_cannot_load_stops_voice_startup_with_its_fix(tmp_path):
    settings = Settings(
        use_fakes=False,
        voice_input_dir=utterance_folder(tmp_path),
        voice_output_dir=tmp_path / "out",
        stt_model="enormous",  # not a Whisper size: refused before any download
        speech_cache_dir=tmp_path / "cache",
    )

    with pytest.raises(StartupError) as caught:
        await open_voice_channel(settings)

    assert isinstance(caught.value.cause, SpeechModelUnavailableError)
    assert "INTAKE_STT_MODEL" in str(caught.value.cause)


def test_push_to_talk_limits_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("INTAKE_VOICE_MAX_RECORD_S", "12.5")
    monkeypatch.setenv("INTAKE_VOICE_MISSES_BEFORE_TYPING", "3")

    options = voice_options(Settings(_env_file=None))

    assert (options.max_record_s, options.misses_before_typing) == (12.5, 3)
    assert options.vad.max_s == 12.5  # hands-free stops at the same limit


def test_barge_in_needs_a_keyboard_so_wav_file_input_plays_replies_to_the_end(tmp_path):
    assert voice_options(Settings(_env_file=None)).barge_in is True
    assert voice_options(Settings(_env_file=None, voice_input_dir=tmp_path)).barge_in is False


async def test_the_voice_channel_can_print_to_a_given_stream_instead_of_the_terminal(tmp_path):
    settings = Settings(
        use_fakes=True,
        voice_input_dir=utterance_folder(tmp_path),
        voice_output_dir=tmp_path / "out",
    )
    screen = io.StringIO()

    channel = await open_voice_channel(settings, output=screen)
    await channel.send("What is your order number?")

    assert "agent> What is your order number?" in screen.getvalue()


def test_hands_free_and_its_end_of_speech_timeouts_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("INTAKE_VOICE_MODE", "hands_free")
    monkeypatch.setenv("INTAKE_VOICE_SILENCE_S", "1.2")
    monkeypatch.setenv("INTAKE_VOICE_NO_SPEECH_S", "6")
    monkeypatch.setenv("INTAKE_VOICE_MAX_RECORD_S", "20")

    options = voice_options(Settings(_env_file=None))

    assert options.hands_free is True
    assert (options.vad.silence_s, options.vad.no_speech_s, options.vad.max_s) == (1.2, 6.0, 20.0)


def test_push_to_talk_is_the_default_and_an_unknown_mode_is_refused(monkeypatch):
    assert voice_options(Settings(_env_file=None)).hands_free is False
    monkeypatch.setenv("INTAKE_VOICE_MODE", "telepathy")

    with pytest.raises(ValidationError, match="voice_mode"):
        Settings(_env_file=None)
