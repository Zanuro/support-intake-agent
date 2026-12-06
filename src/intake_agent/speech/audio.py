"""Pure audio helpers: WAV files and a silence check (standard library only)."""

import io
import math
import wave
from array import array
from pathlib import Path

from intake_agent.speech.port import SAMPLE_WIDTH_BYTES, Audio, InvalidAudioError

MONO = 1
EXPECTED_FORMAT = "16-bit mono PCM WAV"
# RMS below this (about -60 dBFS) holds no speech: digital silence or a quiet room. Anything louder
# goes to the speech model, whose voice-activity filter decides.
SILENCE_RMS = 32


def write_wav(path: Path, audio: Audio) -> None:
    path.write_bytes(wav_bytes(audio))


def wav_bytes(audio: Audio) -> bytes:
    """The audio as a 16-bit mono PCM WAV file, in memory (e.g. to upload it)."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(MONO)
        wav.setsampwidth(SAMPLE_WIDTH_BYTES)
        wav.setframerate(audio.sample_rate)
        wav.writeframes(audio.pcm)
    return buffer.getvalue()


def read_wav(path: Path) -> Audio:
    """A 16-bit mono PCM WAV file; anything else is `InvalidAudioError` naming the file."""
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() != MONO or wav.getsampwidth() != SAMPLE_WIDTH_BYTES:
                raise InvalidAudioError(
                    f"{path} has {wav.getnchannels()} channel(s) of {wav.getsampwidth() * 8}-bit "
                    f"samples; expected {EXPECTED_FORMAT}"
                )
            return Audio(pcm=wav.readframes(wav.getnframes()), sample_rate=wav.getframerate())
    except (wave.Error, EOFError) as exc:
        raise InvalidAudioError(f"{path} is not a {EXPECTED_FORMAT} file ({exc})") from exc
    except OSError as exc:
        raise InvalidAudioError(f"Cannot read {path}: {exc.strerror or exc}") from exc


def is_silent(audio: Audio) -> bool:
    """True for empty audio or audio far too quiet to hold speech (no model call needed)."""
    samples = array("h", audio.pcm)
    if not samples:
        return True
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
    return rms < SILENCE_RMS
