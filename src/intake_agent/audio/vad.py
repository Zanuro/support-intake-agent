"""End-of-speech detection for hands-free voice (TASK-032): pure code, standard library only.

The microphone's blocks are fed in as they arrive; the detector decides when the customer started
talking, and when they stopped (a silence of `silence_s` after speech), gave up (no speech within
`no_speech_s`) or ran out of time (`max_s`). Frames of 20 ms are speech when they are loud enough
above the room's noise floor and cross zero often enough to be a voice: steady room noise and mains
hum never start an utterance. No vendor library, so the web install (without the `local` extra)
can import the voice channel as before.
"""

import itertools
import math
from array import array
from collections import deque
from dataclasses import dataclass
from enum import StrEnum

SAMPLE_WIDTH_BYTES = 2  # 16-bit PCM, as the speech port
FRAME_S = 0.02
START_WINDOW_S = 0.3  # speech must fill `start_s` of this window to start an utterance
NOISE_RISE = 0.005  # per quiet frame: the noise floor follows a louder room slowly (~4 s)
INITIAL_NOISE_CAP = 2.0  # the first frame sets the noise floor, at most this many x min_rms


class VadOutcome(StrEnum):
    ENDED = "ended"  # speech, then `silence_s` of silence
    NO_SPEECH = "no_speech"  # nothing said within `no_speech_s` (or `max_s`)
    MAX_LENGTH = "max_length"  # still talking at `max_s`


@dataclass(frozen=True)
class VadSettings:
    silence_s: float = 0.8  # this much silence after speech ends the utterance
    no_speech_s: float = 8.0  # give up listening when nothing was said for this long
    max_s: float = 30.0  # an utterance stops here, as push-to-talk does
    start_s: float = 0.12  # speech frames needed (within 0.3 s) before it counts as speech
    min_rms: float = 200.0  # about -44 dBFS: anything quieter is never speech
    noise_ratio: float = 3.0  # speech is this many times louder than the room's noise floor
    min_zero_crossings: float = 0.02  # per sample; 50 Hz hum is 0.006, a voice well above 0.03
    pre_roll_s: float = 0.3  # kept before the detected start (soft first syllable)
    tail_s: float = 0.3  # kept after the last speech frame


class SpeechDetector:
    def __init__(self, sample_rate: int, settings: VadSettings) -> None:
        self._rate = sample_rate
        self._settings = settings
        self._frame_samples = round(sample_rate * FRAME_S)
        self._pending = b""
        self._frames = 0
        self._noise: float | None = None
        self._recent: deque[bool] = deque(maxlen=round(START_WINDOW_S / FRAME_S))
        self._start_frame: int | None = None
        self._last_speech_frame = 0
        self.outcome: VadOutcome | None = None

    @property
    def started(self) -> bool:
        return self._start_frame is not None

    @property
    def speech(self) -> tuple[float, float] | None:
        """(start, end) of the speech in seconds from the first sample fed; None: no speech."""
        if self._start_frame is None:
            return None
        return self._start_frame * FRAME_S, (self._last_speech_frame + 1) * FRAME_S

    def feed(self, pcm: bytes) -> VadOutcome | None:
        """The next block of 16-bit mono PCM; the outcome once decided (then None for the rest)."""
        if self.outcome is not None:
            return None
        data = self._pending + pcm
        step = self._frame_samples * SAMPLE_WIDTH_BYTES
        whole = len(data) - len(data) % step
        self._pending = data[whole:]
        for start in range(0, whole, step):
            self.outcome = self._frame(array("h", data[start : start + step]))
            if self.outcome is not None:
                return self.outcome
        return None

    def crop(self, pcm: bytes) -> bytes:
        """The recording cut to the speech plus a little margin; all of it when there was none."""
        found = self.speech
        if found is None:
            return pcm
        start = max(0.0, found[0] - self._settings.pre_roll_s)
        end = found[1] + self._settings.tail_s
        first = round(start * self._rate) * SAMPLE_WIDTH_BYTES
        return pcm[first : round(end * self._rate) * SAMPLE_WIDTH_BYTES]

    def _frame(self, samples: array) -> VadOutcome | None:
        index = self._frames
        self._frames += 1
        voiced = self._is_speech(samples)
        settings = self._settings
        elapsed = self._frames * FRAME_S
        if self._start_frame is None:
            self._recent.append(voiced)
            if sum(self._recent) * FRAME_S >= settings.start_s - 1e-9:
                self._start_frame = index - len(self._recent) + 1 + self._recent.index(True)
                self._last_speech_frame = index
            elif elapsed >= min(settings.no_speech_s, settings.max_s) - 1e-9:
                return VadOutcome.NO_SPEECH
        elif voiced:
            self._last_speech_frame = index
        elif (index - self._last_speech_frame) * FRAME_S >= settings.silence_s - 1e-9:
            return VadOutcome.ENDED
        if self._start_frame is not None and elapsed >= settings.max_s - 1e-9:
            return VadOutcome.MAX_LENGTH
        return None

    def _is_speech(self, samples: array) -> bool:
        """Loud enough above the noise floor and voice-like; quiet frames teach the noise floor
        (it falls at once to a quieter frame and rises slowly)."""
        rms = math.sqrt(sum(s * s for s in samples) / len(samples))
        if self._noise is None:  # a first frame of speech must not pass for the room's noise
            self._noise = min(rms, self._settings.min_rms * INITIAL_NOISE_CAP)
        threshold = max(self._settings.min_rms, self._noise * self._settings.noise_ratio)
        voiced = rms > threshold and _zero_crossings(samples) >= self._settings.min_zero_crossings
        if not voiced:
            self._noise = (
                rms if rms < self._noise else self._noise + (rms - self._noise) * NOISE_RISE
            )
        return voiced


def _zero_crossings(samples: array) -> float:
    """Sign changes per sample."""
    changes = sum((a < 0) != (b < 0) for a, b in itertools.pairwise(samples))
    return changes / max(1, len(samples) - 1)
