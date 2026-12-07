"""End-of-speech detection for hands-free voice (TASK-032), on synthetic audio: silence, tones,
noise and hum built here, no recordings. The detector gets blocks as a microphone sends them."""

import math
import random
import struct

import pytest

from intake_agent.audio.vad import SpeechDetector, VadOutcome, VadSettings

RATE = 16_000
BLOCK = 512  # samples per microphone block (32 ms), not a multiple of the detector's frame


def silence(seconds, level=0):
    rng = random.Random(7)
    return [round(rng.gauss(0, level)) if level else 0 for _ in range(round(seconds * RATE))]


def tone(seconds, hz=220, amplitude=6000):
    return [
        round(amplitude * math.sin(2 * math.pi * hz * i / RATE))
        for i in range(round(seconds * RATE))
    ]


def pcm(samples):
    return struct.pack(f"<{len(samples)}h", *(max(-32768, min(32767, s)) for s in samples))


def feed(samples, settings=None):
    """Feed the audio in microphone blocks until the detector decides; (detector, seconds fed)."""
    detector = SpeechDetector(RATE, settings or VadSettings())
    data = pcm(samples)
    fed = 0
    for start in range(0, len(data), BLOCK * 2):
        block = data[start : start + BLOCK * 2]
        fed += len(block) // 2
        if detector.feed(block) is not None:
            break
    return detector, fed / RATE


def test_speech_then_silence_ends_after_the_silence_timeout():
    detector, fed = feed(silence(0.5) + tone(1.0) + silence(3.0))

    assert detector.outcome is VadOutcome.ENDED
    assert 1.5 + 0.8 <= fed <= 1.5 + 0.8 + 0.1  # stopped about 0.8 s after the speech
    start, end = detector.speech
    assert start == pytest.approx(0.5, abs=0.05)
    assert end == pytest.approx(1.5, abs=0.05)


def test_a_pause_shorter_than_the_timeout_does_not_end_the_utterance():
    detector, _ = feed(tone(0.6) + silence(0.5) + tone(0.6) + silence(2.0))

    assert detector.outcome is VadOutcome.ENDED
    assert detector.speech[1] == pytest.approx(1.7, abs=0.05)  # both words kept


def test_the_silence_timeout_is_a_setting():
    _, fed = feed(tone(0.5) + silence(3.0), VadSettings(silence_s=1.5))

    assert fed == pytest.approx(0.5 + 1.5, abs=0.1)


def test_nothing_said_gives_up_after_the_no_speech_timeout():
    detector, fed = feed(silence(10.0, level=40), VadSettings(no_speech_s=8.0))

    assert detector.outcome is VadOutcome.NO_SPEECH
    assert fed == pytest.approx(8.0, abs=0.05)
    assert detector.speech is None


def test_a_click_shorter_than_the_start_time_is_not_speech():
    detector, _ = feed(silence(0.5) + tone(0.06) + silence(9.0))

    assert detector.outcome is VadOutcome.NO_SPEECH


def test_speech_that_never_stops_is_cut_at_the_maximum_length():
    detector, fed = feed(tone(12.0), VadSettings(max_s=10.0))

    assert detector.outcome is VadOutcome.MAX_LENGTH
    assert fed == pytest.approx(10.0, abs=0.05)


def test_mains_hum_is_not_speech_however_loud():
    """50 Hz hum crosses zero 100 times a second: far fewer than any voice."""
    detector, _ = feed(tone(9.0, hz=50, amplitude=8000))

    assert detector.outcome is VadOutcome.NO_SPEECH


def test_speech_is_found_over_steady_room_noise():
    noisy = silence(1.0, level=300) + [
        a + b for a, b in zip(tone(1.0), silence(1.0, level=300), strict=True)
    ]
    detector, _ = feed(noisy + silence(2.0, level=300))

    assert detector.outcome is VadOutcome.ENDED
    assert detector.speech[0] == pytest.approx(1.0, abs=0.1)


def test_room_noise_alone_does_not_count_as_speech():
    detector, _ = feed(silence(9.0, level=300))

    assert detector.outcome is VadOutcome.NO_SPEECH


def test_the_utterance_is_cropped_to_the_speech_with_a_little_margin():
    samples = silence(2.0) + tone(1.0) + silence(3.0)
    detector, _ = feed(samples)

    cropped = detector.crop(pcm(samples))

    seconds = len(cropped) / 2 / RATE
    assert seconds == pytest.approx(0.3 + 1.0 + 0.3, abs=0.07)  # pre-roll + speech + tail


def test_without_speech_cropping_keeps_everything():
    samples = silence(1.0)
    detector, _ = feed(samples)

    assert detector.crop(pcm(samples)) == pcm(samples)


def test_once_decided_further_audio_changes_nothing():
    detector, _ = feed(tone(0.5) + silence(1.0))
    decided = detector.outcome

    assert detector.feed(pcm(tone(1.0))) is None
    assert detector.outcome is decided


def test_the_start_of_speech_is_reported_once_as_it_happens():
    detector = SpeechDetector(RATE, VadSettings())
    events = [detector.feed(pcm(silence(0.5))), detector.feed(pcm(tone(0.5)))]

    assert events == [None, None]
    assert detector.started
