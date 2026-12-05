"""Audio values and WAV files: pure helpers the speech adapters and the voice channel share."""

import struct
import wave

import pytest

from intake_agent.speech import Audio, InvalidAudioError, SpeechErrorKind
from intake_agent.speech.audio import is_silent, read_wav, write_wav


def tone(samples: list[int], sample_rate: int = 16_000) -> Audio:
    return Audio(pcm=struct.pack(f"<{len(samples)}h", *samples), sample_rate=sample_rate)


def test_a_wav_file_round_trips_samples_and_rate(tmp_path):
    audio = tone([0, 1200, -1200, 32767, -32768] * 3200)  # 1 s at 16 kHz
    path = tmp_path / "clip.wav"

    write_wav(path, audio)
    loaded = read_wav(path)

    assert loaded == audio
    assert loaded.duration_s == 1.0


def test_a_file_that_is_not_a_wav_is_invalid_audio(tmp_path):
    path = tmp_path / "notes.wav"
    path.write_text("not audio")

    with pytest.raises(InvalidAudioError, match=r"notes\.wav") as caught:
        read_wav(path)
    assert caught.value.kind is SpeechErrorKind.INVALID_AUDIO


def test_a_stereo_wav_is_invalid_audio_naming_the_expected_format(tmp_path):
    path = tmp_path / "stereo.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\x00" * 400)

    with pytest.raises(InvalidAudioError, match="16-bit mono"):
        read_wav(path)


def test_a_missing_file_is_invalid_audio_naming_the_path(tmp_path):
    with pytest.raises(InvalidAudioError, match=r"missing\.wav"):
        read_wav(tmp_path / "missing.wav")


@pytest.mark.parametrize(
    ("samples", "silent"),
    [
        ([], True),  # nothing recorded
        ([0] * 16_000, True),  # digital silence
        ([12, -9, 7, -11] * 4_000, True),  # a quiet room, far below speech
        ([0, 3000, 0, -3000] * 4_000, False),  # speech level
    ],
)
def test_silence_is_audio_too_quiet_to_hold_speech(samples, silent):
    assert is_silent(tone(samples)) is silent


@pytest.mark.parametrize(
    ("pcm", "sample_rate"),
    [(b"\x00\x01\x02", 16_000), (b"\x00\x00", 0)],  # half a sample; no sample rate
)
def test_audio_that_is_not_whole_16_bit_samples_at_a_rate_is_invalid(pcm, sample_rate):
    with pytest.raises(InvalidAudioError):
        Audio(pcm=pcm, sample_rate=sample_rate)
