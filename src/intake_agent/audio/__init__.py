"""AudioIO port (microphone + speaker) and its adapters. The sound-device adapter imports
`sounddevice` lazily, so importing this package never needs an audio device or PortAudio."""

from intake_agent.audio.port import (
    AudioDeviceUnavailableError,
    AudioError,
    AudioErrorKind,
    AudioIO,
    MicrophoneBlockedError,
    PlaybackFailedError,
    RecordingFailedError,
)

__all__ = [
    "AudioDeviceUnavailableError",
    "AudioError",
    "AudioErrorKind",
    "AudioIO",
    "MicrophoneBlockedError",
    "PlaybackFailedError",
    "RecordingFailedError",
]
