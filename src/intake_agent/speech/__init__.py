"""Speech ports (SpeechToText, TextToSpeech) and their adapters (ADR-C).

The real adapters import their vendor libraries lazily, so importing this package stays light.
"""

from intake_agent.speech.port import (
    Audio,
    InvalidAudioError,
    RecordedAudio,
    RecordingToText,
    SpeechError,
    SpeechErrorKind,
    SpeechModelUnavailableError,
    SpeechToText,
    SynthesisFailedError,
    TextToSpeech,
    Transcript,
    TranscriptionFailedError,
)

__all__ = [
    "Audio",
    "InvalidAudioError",
    "RecordedAudio",
    "RecordingToText",
    "SpeechError",
    "SpeechErrorKind",
    "SpeechModelUnavailableError",
    "SpeechToText",
    "SynthesisFailedError",
    "TextToSpeech",
    "Transcript",
    "TranscriptionFailedError",
]
