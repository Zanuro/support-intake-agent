"""Pure: which Kokoro voice speaks a reply, and which phoneme language that voice needs."""

from collections.abc import Mapping

from intake_agent.speech.port import SpeechModelUnavailableError


def voice_for(language: str | None, *, default: str, by_language: Mapping[str, str]) -> str:
    """The voice configured for the reply's language (e.g. "es" → "ef_dora"), else the default."""
    if language is None:
        return default
    return by_language.get(language, default)


# Kokoro voice names start with a language letter ("af_heart" = American English, female).
_PHONEME_LANGUAGES = {"a": "en-us", "b": "en-gb", "e": "es", "p": "pt-br"}
VOICE_GENDERS = ("f", "m")  # the second letter


def phoneme_language(voice: str) -> str:
    """The espeak-ng language Kokoro needs to phonemise text for this voice."""
    language = _PHONEME_LANGUAGES.get(voice[:1]) if voice[1:2] in VOICE_GENDERS else None
    if language is None:
        raise SpeechModelUnavailableError(
            f"Voice {voice!r} is not an English, Spanish or Portuguese Kokoro voice. Fix: set "
            "INTAKE_TTS_VOICE / INTAKE_TTS_VOICES to voices such as af_heart (English), "
            "ef_dora (Spanish) or pf_dora (Portuguese)."
        )
    return language
