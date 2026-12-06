"""Spoken form of a reply (pure): what the voice says, while the screen shows the text as is.

Kokoro reads "NG-482913" as a number ("NG four hundred eighty-two thousand…"), so ids are spelled
out one character at a time: "N G, 4 8 2 9 1 3". Email addresses are spelled too (TASK-032):
said as written, Whisper heard them back 0/2 times, so a mishearing could slip through the
read-back; spelled, "D, A, N, A; dot; …; at; E, X, A, M, P, L, E; dot; com" comes back exactly.
"""

import re

from intake_agent.domain.language import DEFAULT_LANGUAGE

# An id: capital-letter prefix, a hyphen, then capitals/digits (NG-482913).
_ID = re.compile(r"\b([A-Z]{2,4})-([A-Z0-9]{4,8})\b")
_EMAIL = re.compile(r"\b[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
_EMAIL_PART = re.compile(r"[A-Za-z0-9]+|[._+-]")
# How each symbol of an address is said, per conversation language.
_SYMBOL_WORDS = {
    "en": {"@": "at", ".": "dot", "_": "underscore", "-": "dash", "+": "plus"},
    "es": {"@": "arroba", ".": "punto", "_": "guion bajo", "-": "guion", "+": "más"},
    "pt": {"@": "arroba", ".": "ponto", "_": "underline", "-": "hífen", "+": "mais"},
}


def speakable(text: str, language: str | None = None) -> str:
    """The reply as the voice should say it: ids and email addresses spelled out (symbols in
    `language`, default English), everything else as written."""
    words = _SYMBOL_WORDS.get(language or DEFAULT_LANGUAGE, _SYMBOL_WORDS[DEFAULT_LANGUAGE])
    spelled = _EMAIL.sub(lambda match: _spell_email(match.group(), words), text)
    return _ID.sub(_spell_id, spelled)


def _spell_id(match: re.Match[str]) -> str:
    return ", ".join(" ".join(part) for part in match.groups())


def _spell_email(email: str, words: dict[str, str]) -> str:
    """Letters and digits one by one, symbols as words; the top-level domain ("com") as a word.
    Groups are set apart with "; ": with commas only, Whisper ran "…L, D, at, E…" together as
    the letters "l-d-a-t-e" (TTS → STT probe, 8 addresses x 2 sentences: 12/16 with commas,
    15/16 with semicolons)."""
    rest, _, top_level = email.rpartition(".")
    said = [words[part] if part in words else ", ".join(part.upper()) for part in _parts(rest)]
    return "; ".join([*said, words["."], top_level.lower()])


def _parts(text: str) -> list[str]:
    local, _, domain = text.partition("@")
    return [*_EMAIL_PART.findall(local), "@", *_EMAIL_PART.findall(domain)]


# A sentence ends at . ! ? (or …) followed by white space. Spelled emails use "; " inside, so an
# address never splits; "N G, 4 8 2 9 1 3" has no full stop inside either.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def sentences(text: str) -> list[str]:
    """The spoken reply in sentences: the voice says the first while the rest is synthesised."""
    return [part for part in _SENTENCE_END.split(text.strip()) if part]
