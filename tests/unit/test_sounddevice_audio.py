"""Sound-device adapter against a stand-in for the `sounddevice` module (no PortAudio, no device).

The real microphone and speaker are checked by hand (`make voice`); see the README."""

import asyncio
import threading
import time

import pytest

from intake_agent.audio import (
    AudioDeviceUnavailableError,
    MicrophoneBlockedError,
    PlaybackFailedError,
    RecordingFailedError,
)
from intake_agent.audio.sounddevice_adapter import SoundDeviceAudio
from intake_agent.speech import Audio


class StandInPortAudioError(Exception):
    pass


class StandInSoundDevice:
    """Answers like `sounddevice`: `query_devices(kind=...)` raises PortAudioError for a missing
    default device."""

    PortAudioError = StandInPortAudioError

    def __init__(
        self, *, devices=("input", "output"), mic_chunks=(), stream_error=None, play_error=None
    ):
        self._devices = devices
        self._mic_chunks = list(mic_chunks)
        self._stream_error = stream_error
        self._play_error = play_error
        self.streams = []
        self.played = []

    def query_devices(self, device=None, kind=None):
        if kind not in self._devices:
            raise StandInPortAudioError(f"Error querying device -1 ({kind})")
        return {"name": f"Built-in {kind}"}

    def RawOutputStream(self, *, samplerate, channels, dtype):
        stream = StandInOutputStream(samplerate, channels, dtype, self._play_error)
        self.played.append(stream)
        return stream

    def RawInputStream(self, *, samplerate, channels, dtype, callback):
        if self._stream_error is not None:
            raise self._stream_error
        stream = StandInInputStream(samplerate, channels, dtype, callback, self._mic_chunks)
        self.streams.append(stream)
        return stream


class StandInOutputStream:
    """Remembers what was written; leaving the `with` block plays the rest and closes. Each write
    takes `write_s` (a real stream blocks until the device has room)."""

    write_s = 0.0

    def __init__(self, samplerate, channels, dtype, error):
        self.settings = (samplerate, channels, dtype)
        self._error = error
        self.written = b""
        self.closed = False
        self.aborted = False

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True

    def write(self, data):
        if self._error is not None:
            raise self._error
        time.sleep(self.write_s)
        self.written += bytes(data)

    def abort(self):
        self.aborted = True


class StandInInputStream:
    """Delivers the microphone chunks to the callback as soon as it is started."""

    def __init__(self, samplerate, channels, dtype, callback, chunks):
        self.settings = (samplerate, channels, dtype)
        self._callback = callback
        self._chunks = chunks
        self.closed = False
        self.opened_on = threading.current_thread()

    def start(self):
        for chunk in self._chunks:
            self._callback(chunk, len(chunk) // 2, None, None)

    def stop(self):
        pass

    def close(self):
        self.closed = True


async def test_no_microphone_is_a_startup_error_that_says_so():
    audio = SoundDeviceAudio(lambda: StandInSoundDevice(devices=("output",)))

    with pytest.raises(AudioDeviceUnavailableError, match="microphone"):
        await asyncio.wait_for(audio.check_ready(), timeout=5)


async def test_portaudio_missing_is_a_startup_error_with_the_install_fix():
    def load():
        raise OSError("PortAudio library not found")

    with pytest.raises(AudioDeviceUnavailableError, match="libportaudio2"):
        await asyncio.wait_for(SoundDeviceAudio(load).check_ready(), timeout=5)


VOICE_CHUNK = b"\x10\x00\xf0\xff" * 800  # 1600 samples = 0.1 s at 16 kHz


async def record_until_stopped(audio):
    stop = asyncio.Event()
    recording = asyncio.create_task(audio.record(stop))
    await asyncio.sleep(0.01)  # the customer talks…
    stop.set()  # …and presses Enter
    return await asyncio.wait_for(recording, timeout=5)


async def test_recording_returns_what_the_microphone_heard_until_stopped_as_16_khz_mono():
    sd = StandInSoundDevice(mic_chunks=[VOICE_CHUNK, VOICE_CHUNK])

    recorded = await record_until_stopped(SoundDeviceAudio(lambda: sd))

    assert recorded == Audio(pcm=VOICE_CHUNK * 2, sample_rate=16_000)
    [stream] = sd.streams
    assert stream.settings == (16_000, 1, "int16")
    assert stream.closed


async def test_a_microphone_giving_only_digital_silence_is_reported_as_blocked_with_the_fix():
    blocked = StandInSoundDevice(mic_chunks=[b"\x00\x00" * 1600] * 5)  # what macOS gives

    with pytest.raises(MicrophoneBlockedError, match="Privacy & Security"):
        await record_until_stopped(SoundDeviceAudio(lambda: blocked))


async def test_a_device_error_when_recording_starts_is_a_recording_failure():
    sd = StandInSoundDevice(stream_error=StandInPortAudioError("Error opening InputStream"))

    with pytest.raises(RecordingFailedError, match="Error opening InputStream"):
        await record_until_stopped(SoundDeviceAudio(lambda: sd))


async def test_playing_writes_the_reply_to_the_speaker_at_its_own_sample_rate():
    sd = StandInSoundDevice()
    reply = Audio(pcm=VOICE_CHUNK, sample_rate=24_000)

    await asyncio.wait_for(SoundDeviceAudio(lambda: sd).play(reply), timeout=5)

    [stream] = sd.played
    assert stream.settings == (24_000, 1, "int16")
    assert stream.written == VOICE_CHUNK
    assert stream.closed


async def test_a_device_error_while_playing_is_a_playback_failure():
    sd = StandInSoundDevice(play_error=StandInPortAudioError("Unanticipated host error"))
    reply = Audio(pcm=VOICE_CHUNK, sample_rate=24_000)

    with pytest.raises(PlaybackFailedError, match="Unanticipated host error"):
        await asyncio.wait_for(SoundDeviceAudio(lambda: sd).play(reply), timeout=5)


async def test_used_only_as_a_speaker_it_does_not_need_a_microphone():
    speaker = SoundDeviceAudio(lambda: StandInSoundDevice(devices=("output",)), need_input=False)

    await asyncio.wait_for(speaker.check_ready(), timeout=5)  # no error


async def test_opening_the_microphone_happens_off_the_event_loop():
    """Opening can block for long (macOS shows its microphone permission dialog meanwhile)."""
    sd = StandInSoundDevice(mic_chunks=[VOICE_CHUNK])

    await record_until_stopped(SoundDeviceAudio(lambda: sd))

    [stream] = sd.streams
    assert stream.opened_on is not threading.current_thread()


async def test_playing_to_the_end_says_it_was_heard_in_full():
    sd = StandInSoundDevice()
    reply = Audio(pcm=VOICE_CHUNK * 10, sample_rate=16_000)  # 1 s, written in short blocks

    finished = await asyncio.wait_for(SoundDeviceAudio(lambda: sd).play(reply), timeout=5)

    assert finished is True
    [stream] = sd.played
    assert stream.written == reply.pcm and not stream.aborted


async def test_barge_in_stops_playback_at_once_and_drops_what_is_still_queued(monkeypatch):
    monkeypatch.setattr(StandInOutputStream, "write_s", 0.02)  # the stand-in device's pace
    sd = StandInSoundDevice()
    reply = Audio(pcm=VOICE_CHUNK * 50, sample_rate=16_000)  # 5 s of speech
    stop = asyncio.Event()

    playing = asyncio.create_task(SoundDeviceAudio(lambda: sd).play(reply, stop))
    await asyncio.sleep(0.1)  # the customer presses Enter while the agent speaks
    stop.set()
    finished = await asyncio.wait_for(playing, timeout=1)

    assert finished is False
    [stream] = sd.played
    assert 0 < len(stream.written) < len(reply.pcm)
    assert stream.aborted and stream.closed


async def test_each_microphone_block_reaches_the_listener_on_the_event_loop():
    sd = StandInSoundDevice(mic_chunks=[VOICE_CHUNK, VOICE_CHUNK])
    loop_thread = threading.current_thread()
    heard = []
    stop = asyncio.Event()

    def listen(block):
        heard.append((block, threading.current_thread()))
        if len(heard) == 2:
            stop.set()

    recorded = await asyncio.wait_for(SoundDeviceAudio(lambda: sd).record(stop, listen), 5)

    assert [block for block, _ in heard] == [VOICE_CHUNK, VOICE_CHUNK]
    assert all(thread is loop_thread for _, thread in heard)
    assert recorded == Audio(pcm=VOICE_CHUNK * 2, sample_rate=16_000)
