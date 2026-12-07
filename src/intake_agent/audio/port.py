"""AudioIO port: what the voice channel needs from a microphone and a speaker.

No vendor imports. Audio is the speech port's 16-bit mono PCM (`intake_agent.speech.Audio`).
"""

import asyncio
from collections.abc import Callable
from enum import StrEnum
from typing import Protocol

from intake_agent.speech import Audio

# Called with each recorded block of 16-bit mono PCM (TASK-032: hands-free listening).
type BlockListener = Callable[[bytes], None]


class AudioErrorKind(StrEnum):
    """How an audio step failed; the `kind` of an `errors[]` entry with stage `audio`."""

    NO_DEVICE = "no_device"
    MIC_BLOCKED = "mic_blocked"
    RECORDING_FAILED = "recording_failed"
    PLAYBACK_FAILED = "playback_failed"


class AudioError(Exception):
    """An audio step failed. The message is fit to show as a labelled line (it names the fix)."""

    kind: AudioErrorKind


class AudioDeviceUnavailableError(AudioError):
    """No microphone / speaker (or no audio input files) to talk with: voice can't start."""

    kind = AudioErrorKind.NO_DEVICE


class MicrophoneBlockedError(AudioError):
    """The microphone delivers nothing but digital silence: the OS is blocking it."""

    kind = AudioErrorKind.MIC_BLOCKED


class RecordingFailedError(AudioError):
    """Recording this utterance failed (device error, unreadable input file)."""

    kind = AudioErrorKind.RECORDING_FAILED


class PlaybackFailedError(AudioError):
    """Playing this reply failed (device error, output file not writable)."""

    kind = AudioErrorKind.PLAYBACK_FAILED


class AudioIO(Protocol):
    async def check_ready(self) -> None:
        """Startup check; raises `AudioDeviceUnavailableError` with the fix."""
        ...

    async def record(
        self, stop: asyncio.Event, on_block: BlockListener | None = None
    ) -> Audio | None:
        """One utterance, recorded until `stop` is set; None when there is no more input (a
        file-driven source ran out). `on_block` gets each block of PCM as it is recorded, on the
        event loop (hands-free end-of-speech detection). Raises `AudioError`."""
        ...

    async def play(self, audio: Audio, stop: asyncio.Event | None = None) -> bool:
        """Play the audio to the end, or until `stop` is set (barge-in: what is still queued is
        dropped at once). True when it was played in full. Raises `PlaybackFailedError`."""
        ...
