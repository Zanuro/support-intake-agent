"""Pure: turn a recogniser's segments into a `Transcript`."""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from intake_agent.speech.port import Transcript

MIN_SEGMENT_S = 0.01  # a zero-length segment still counts a little


@dataclass(frozen=True)
class Segment:
    """One recognised stretch of speech, as the adapter reads it from the recogniser."""

    text: str
    start: float
    end: float
    avg_logprob: float  # mean log-probability of its tokens
    no_speech_prob: float  # the recogniser's belief that this stretch holds no speech


def build_transcript(
    segments: Sequence[Segment], *, language: str, duration_s: float, min_confidence: float
) -> Transcript:
    heard = [s for s in segments if s.text.strip()]
    if not heard:
        return Transcript.empty(duration_s)
    text = " ".join(" ".join(s.text.split()) for s in heard)
    score = confidence(heard)
    return Transcript(
        text=text,
        language=language,
        duration_s=duration_s,
        confidence=score,
        low_confidence=score < min_confidence,
    )


def confidence(segments: Sequence[Segment]) -> float:
    """Mean token probability (exp of avg_logprob) weighted by segment length and discounted by
    the no-speech probability: 0 = surely wrong or not speech, 1 = sure."""
    weights = [max(s.end - s.start, MIN_SEGMENT_S) for s in segments]
    scores = [math.exp(s.avg_logprob) * (1.0 - s.no_speech_prob) for s in segments]
    return min(1.0, sum(w * c for w, c in zip(weights, scores, strict=True)) / sum(weights))
