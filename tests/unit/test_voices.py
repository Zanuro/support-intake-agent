"""Choosing a Kokoro voice for a reply's language, and the phoneme language that voice needs."""

import pytest

from intake_agent.speech import SpeechModelUnavailableError
from intake_agent.speech.voices import phoneme_language, voice_for

VOICES = {"es": "ef_dora", "pt": "pf_dora"}


@pytest.mark.parametrize(
    ("language", "voice"),
    [
        ("es", "ef_dora"),
        ("pt", "pf_dora"),
        ("en", "af_heart"),
        ("fr", "af_heart"),
        (None, "af_heart"),
    ],
)
def test_a_reply_is_spoken_in_its_language_voice_or_the_default_voice(language, voice):
    assert voice_for(language, default="af_heart", by_language=VOICES) == voice


@pytest.mark.parametrize(
    ("voice", "language"),
    [("af_heart", "en-us"), ("bm_george", "en-gb"), ("ef_dora", "es"), ("pf_dora", "pt-br")],
)
def test_the_voice_name_prefix_gives_the_phoneme_language(voice, language):
    assert phoneme_language(voice) == language


@pytest.mark.parametrize("voice", ["zf_xiaobei", "", "heart"])
def test_a_voice_in_an_unsupported_language_is_unavailable_with_the_fix(voice):
    with pytest.raises(SpeechModelUnavailableError, match=r"Fix: .*af_heart"):
        phoneme_language(voice)
