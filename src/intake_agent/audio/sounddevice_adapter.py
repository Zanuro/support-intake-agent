"""AudioIO on `sounddevice` (PortAudio): the real microphone and speaker.

The `sounddevice` module comes from an injected loader and is imported only inside
`load_sounddevice`, so the unit lane and the Docker gate never need PortAudio or a device.
Device calls run in worker threads; the event loop never blocks on audio.
"""

import asyncio
import threading
from collections.abc import Buffer, Callable
from typing import Protocol, Self

from intake_agent.audio.port import (
    AudioDeviceUnavailableError,
    BlockListener,
    MicrophoneBlockedError,
    PlaybackFailedError,
    RecordingFailedError,
)
from intake_agent.speech import Audio
from intake_agent.speech.port import SAMPLE_WIDTH_BYTES

RECORD_SAMPLE_RATE = 16_000  # what Whisper works at: no resampling needed
MONO = 1
SAMPLE_FORMAT = "int16"  # the speech port's 16-bit PCM
PLAY_BLOCK_S = 0.05  # playback is written in blocks this long: barge-in is heard within one
BLOCKED_AFTER_S = 0.3  # a shorter all-zero recording is just a quick double press of Enter
MIC_BLOCKED_FIX = (
    "The microphone recorded nothing but digital silence, so the system is blocking it. Fix: "
    "on macOS open System Settings → Privacy & Security → Microphone, allow your terminal app "
    "and restart it; meanwhile you can type your answers."
)


# PortAudio calls it from its own thread with each block of samples (bytes-like, int16).
InputCallback = Callable[[Buffer, int, object, object], None]


class InputStream(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def close(self) -> None: ...


class OutputStream(Protocol):
    def __enter__(self) -> Self: ...
    def __exit__(self, *exc_info: object) -> None: ...
    def write(self, data: Buffer) -> object: ...
    def abort(self) -> None: ...


class SoundDeviceLib(Protocol):
    """The part of the `sounddevice` module this adapter uses."""

    @property
    def PortAudioError(self) -> type[Exception]: ...  # the module's own name

    def query_devices(self, device: int | str | None = None, kind: str | None = None) -> object: ...

    def RawOutputStream(  # the module's own name
        self, *, samplerate: float, channels: int, dtype: str
    ) -> OutputStream: ...

    def RawInputStream(  # the module's own name
        self, *, samplerate: float, channels: int, dtype: str, callback: InputCallback
    ) -> InputStream: ...


def _blocked(recorded: Audio) -> bool:
    """Exact zeros throughout: a real microphone always has some noise, so the OS is muting it
    (macOS does this when the terminal has no microphone permission)."""
    return recorded.duration_s >= BLOCKED_AFTER_S and not recorded.pcm.strip(b"\x00")


def _play(sd: SoundDeviceLib, audio: Audio, stopped: threading.Event) -> bool:
    """Blocking: write the samples in short blocks (a write waits until the device has room), so
    `stopped` is seen within a block; then abort, dropping what is queued. Leaving the stream
    after the last block waits until it has been played. True when played in full."""
    block = round(audio.sample_rate * PLAY_BLOCK_S) * SAMPLE_WIDTH_BYTES
    with sd.RawOutputStream(
        samplerate=audio.sample_rate, channels=MONO, dtype=SAMPLE_FORMAT
    ) as stream:
        for start in range(0, len(audio.pcm), block):
            if stopped.is_set():
                stream.abort()
                return False
            stream.write(audio.pcm[start : start + block])
    return True


async def _relay(stop: asyncio.Event, stopped: threading.Event) -> None:
    """The event loop's stop signal, passed on to the playback thread."""
    await stop.wait()
    stopped.set()


def _open_input(sd: SoundDeviceLib, callback: InputCallback) -> InputStream:
    stream = sd.RawInputStream(
        samplerate=RECORD_SAMPLE_RATE, channels=MONO, dtype=SAMPLE_FORMAT, callback=callback
    )
    stream.start()
    return stream


def _close(stream: InputStream) -> None:
    stream.stop()
    stream.close()


class SoundDeviceAudio:
    def __init__(self, load: Callable[[], SoundDeviceLib], *, need_input: bool = True) -> None:
        """`need_input=False`: used only as a speaker (the customer's audio comes from files)."""
        self._load = load
        self._need_input = need_input
        self._sd: SoundDeviceLib | None = None
        self._lock = threading.Lock()

    async def check_ready(self) -> None:
        """Startup check: there is a default microphone (if needed) and speaker."""
        await asyncio.to_thread(self._check_devices)

    async def record(
        self, stop: asyncio.Event, on_block: BlockListener | None = None
    ) -> Audio | None:
        """Record from the default microphone until `stop` is set; each block also goes to
        `on_block`, on the event loop."""
        sd = self._lib()
        chunks: list[bytes] = []
        loop = asyncio.get_running_loop()

        def collect(block: Buffer, frames: int, time: object, status: object) -> None:
            data = bytes(block)
            chunks.append(data)
            if on_block is not None:
                loop.call_soon_threadsafe(on_block, data)

        try:  # opening can block (macOS asks for microphone permission the first time)
            stream = await asyncio.to_thread(_open_input, sd, collect)
        except sd.PortAudioError as exc:
            raise RecordingFailedError(f"Recording from the microphone failed: {exc}") from exc
        try:
            await stop.wait()
        finally:
            await asyncio.to_thread(_close, stream)
        recorded = Audio(pcm=b"".join(chunks), sample_rate=RECORD_SAMPLE_RATE)
        if _blocked(recorded):
            raise MicrophoneBlockedError(MIC_BLOCKED_FIX)
        return recorded

    async def play(self, audio: Audio, stop: asyncio.Event | None = None) -> bool:
        """Play to the default speaker and return when it has been heard, or as soon as `stop`
        is set (False)."""
        sd = self._lib()
        stopped = threading.Event()
        relay = asyncio.create_task(_relay(stop, stopped)) if stop is not None else None
        try:
            return await asyncio.to_thread(_play, sd, audio, stopped)
        except sd.PortAudioError as exc:
            raise PlaybackFailedError(f"Playing the reply failed: {exc}") from exc
        finally:
            stopped.set()  # cancelled (Ctrl-C): the playback thread stops too
            if relay is not None:
                relay.cancel()

    def _check_devices(self) -> None:
        sd = self._lib()
        needed = [("input", "microphone")] if self._need_input else []
        for kind, name in [*needed, ("output", "speaker")]:
            try:
                sd.query_devices(kind=kind)
            except (sd.PortAudioError, ValueError) as exc:
                raise AudioDeviceUnavailableError(
                    f"No {name} found ({exc}). Fix: connect one or pick it as the default "
                    "device in the system sound settings."
                ) from exc

    def _lib(self) -> SoundDeviceLib:
        with self._lock:
            if self._sd is None:
                self._sd = self._load_translated()
            return self._sd

    def _load_translated(self) -> SoundDeviceLib:
        try:
            return self._load()
        except (ImportError, OSError) as exc:  # Linux without the PortAudio library
            raise AudioDeviceUnavailableError(
                f"Audio is not available ({exc}). Fix: on Linux install PortAudio "
                "(`apt install libportaudio2`); the sounddevice wheels for macOS and Windows "
                "bring their own, so run `uv sync` there."
            ) from exc


def load_sounddevice() -> SoundDeviceLib:
    """The real `sounddevice` module, imported here (it loads PortAudio on import)."""
    import sounddevice

    return sounddevice
