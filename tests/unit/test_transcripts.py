"""Building a Transcript from recogniser segments: text, language, confidence, low-confidence."""

import math

import pytest

from intake_agent.speech.transcripts import Segment, build_transcript

MIN_CONFIDENCE = 0.4


def segment(text: str, start: float = 0.0, end: float = 1.0, avg_logprob: float = -0.1,
            no_speech_prob: float = 0.0) -> Segment:  # fmt: skip
    return Segment(
        text=text, start=start, end=end, avg_logprob=avg_logprob, no_speech_prob=no_speech_prob
    )


def test_segment_texts_join_into_one_tidy_transcript_with_language_and_duration():
    transcript = build_transcript(
        [segment(" Hi, my order"), segment("  is late.  ", start=1.0, end=2.0)],
        language="en",
        duration_s=2.5,
        min_confidence=MIN_CONFIDENCE,
    )

    assert transcript.text == "Hi, my order is late."
    assert transcript.language == "en"
    assert transcript.duration_s == 2.5


def test_confidence_is_the_duration_weighted_token_probability_discounted_by_no_speech():
    clear = segment("Order NG one two three.", end=3.0, avg_logprob=math.log(0.9))
    mumbled = segment("uh", start=3.0, end=4.0, avg_logprob=math.log(0.5), no_speech_prob=0.2)

    transcript = build_transcript(
        [clear, mumbled], language="en", duration_s=4.0, min_confidence=MIN_CONFIDENCE
    )

    # (3 s x 0.9 + 1 s x 0.5 x (1 - 0.2)) / 4 s
    assert transcript.confidence == pytest.approx((3 * 0.9 + 1 * 0.5 * 0.8) / 4)


@pytest.mark.parametrize(("probability", "low"), [(0.3, True), (0.4, False), (0.85, False)])
def test_a_transcript_below_the_minimum_confidence_is_flagged_low(probability, low):
    transcript = build_transcript(
        [segment("my order is late", avg_logprob=math.log(probability))],
        language="en",
        duration_s=1.0,
        min_confidence=MIN_CONFIDENCE,
    )

    assert transcript.low_confidence is low


@pytest.mark.parametrize("segments", [[], [segment("   ")]], ids=["no segments", "blank text"])
def test_nothing_recognised_is_an_empty_transcript_not_a_low_confidence_one(segments):
    transcript = build_transcript(
        segments, language="nn", duration_s=2.0, min_confidence=MIN_CONFIDENCE
    )

    assert transcript.is_empty
    assert transcript.text == ""
    assert transcript.language is None  # a language guessed from silence means nothing
    assert transcript.confidence == 0.0
    assert transcript.low_confidence is False
    assert transcript.duration_s == 2.0
