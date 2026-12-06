"""File-driven audio: WAV files play the customer's part (demos, scenario runs, checking the real
voice path without a microphone); replies go to a speaker or into WAV files."""

import asyncio

import pytest

from intake_agent.audio import (
    AudioDeviceUnavailableError,
    PlaybackFailedError,
    RecordingFailedError,
)
from intake_agent.audio.fake import FakeAudio
from intake_agent.audio.wav_files import WavFileAudio
from intake_agent.speech import Audio
from intake_agent.speech.audio import read_wav, write_wav

ONE = Audio(pcm=b"\x01\x00" * 1600, sample_rate=16_000)
TWO = Audio(pcm=b"\x02\x00" * 3200, sample_rate=16_000)


async def record(audio):
    return await asyncio.wait_for(audio.record(asyncio.Event()), timeout=5)


async def test_the_customer_says_each_wav_file_in_name_order_then_has_nothing_more(tmp_path):
    write_wav(tmp_path / "02-yes.wav", TWO)
    write_wav(tmp_path / "01-order.wav", ONE)
    (tmp_path / "notes.txt").write_text("not audio")
    audio = WavFileAudio(tmp_path)

    assert [await record(audio), await record(audio), await record(audio)] == [ONE, TWO, None]


async def test_an_input_folder_without_wav_files_is_a_startup_error_naming_it(tmp_path):
    missing = tmp_path / "no-such-folder"

    with pytest.raises(AudioDeviceUnavailableError, match="no-such-folder"):
        await asyncio.wait_for(WavFileAudio(missing).check_ready(), timeout=5)


async def test_an_unreadable_wav_file_is_a_recording_failure_naming_the_file(tmp_path):
    (tmp_path / "01-broken.wav").write_bytes(b"not a wav file")

    with pytest.raises(RecordingFailedError, match=r"01-broken\.wav"):
        await record(WavFileAudio(tmp_path))


async def test_replies_are_played_on_the_speaker_it_was_given(tmp_path):
    write_wav(tmp_path / "01.wav", ONE)
    speaker = FakeAudio()
    audio = WavFileAudio(tmp_path, speaker=speaker)

    await asyncio.wait_for(audio.check_ready(), timeout=5)
    await asyncio.wait_for(audio.play(TWO), timeout=5)

    assert speaker.played == [TWO]


async def test_a_missing_speaker_is_a_startup_error_too(tmp_path):
    write_wav(tmp_path / "01.wav", ONE)
    no_speaker = FakeAudio(unavailable=AudioDeviceUnavailableError("No speaker found"))

    with pytest.raises(AudioDeviceUnavailableError, match="No speaker"):
        await asyncio.wait_for(WavFileAudio(tmp_path, speaker=no_speaker).check_ready(), 5)


async def test_replies_can_be_written_as_numbered_wav_files_instead(tmp_path):
    write_wav(tmp_path / "01.wav", ONE)
    out = tmp_path / "replies"
    audio = WavFileAudio(tmp_path, output_dir=out)

    await asyncio.wait_for(audio.check_ready(), timeout=5)
    await asyncio.wait_for(audio.play(ONE), timeout=5)
    await asyncio.wait_for(audio.play(TWO), timeout=5)

    assert sorted(p.name for p in out.iterdir()) == ["reply-001.wav", "reply-002.wav"]
    assert read_wav(out / "reply-002.wav") == TWO


async def test_an_unwritable_reply_folder_is_a_playback_failure(tmp_path):
    write_wav(tmp_path / "01.wav", ONE)
    not_a_dir = tmp_path / "replies-is-a-file"
    not_a_dir.write_text("")

    with pytest.raises(PlaybackFailedError, match="replies-is-a-file"):
        await asyncio.wait_for(WavFileAudio(tmp_path, output_dir=not_a_dir).play(ONE), 5)


async def test_a_stop_reaches_the_speaker_and_its_answer_comes_back(tmp_path):
    write_wav(tmp_path / "01.wav", ONE)
    speaker = FakeAudio(play_s=5)
    audio = WavFileAudio(tmp_path, speaker=speaker)
    stop = asyncio.Event()
    stop.set()

    assert await asyncio.wait_for(audio.play(TWO, stop), timeout=5) is False
