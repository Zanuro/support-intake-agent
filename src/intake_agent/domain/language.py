"""The conversation language (bonus B2): which of en / es / pt the customer is writing in.

A deterministic guess per customer turn from short marker-word lists (function words and a few
intake words that only one of the three languages uses) plus accent cues (ñ ¿ ¡ for Spanish, ã õ ç
for Portuguese). A turn is only called when one language clearly wins; short or id-only turns
("ok", "NG-123456", "sí") are "not sure" and keep the current language (`next_language`), so the
conversation never flips on a one-word answer. Voice adds Whisper's detected language. Pure code.
"""

import re
import unicodedata
from enum import StrEnum


class Language(StrEnum):
    EN = "en"
    ES = "es"
    PT = "pt"


SUPPORTED: frozenset[str] = frozenset(Language)
DEFAULT_LANGUAGE = Language.EN  # the greeting's language, until the customer shows another one
LANGUAGE_NAMES: dict[Language, str] = {
    Language.EN: "English",
    Language.ES: "Spanish",
    Language.PT: "Portuguese",
}


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Matched against the word with its accents removed: none of these is common in the other two.
_MARKERS: dict[Language, frozenset[str]] = {
    Language.EN: _words(
        "the my is it its i im ive ill was were and of to with have has had this that please "
        "order number hi hello thanks thank you your arrived received broken high low medium "
        "wrong damaged at on in from for but what when sorry would can cant dont did got "
        "just yes yeah really very so an not write english need by be been will which our we "
        "they urgent urgency tent stove boots came"
    ),
    Language.ES: _words(
        "el los las mi mis es y pero con del al muy una unos unas un lo su sus yo hola gracias "
        "llego llegaron llegado roto rota rotos rotas recibi pierde cuando van bastante necesito "
        "viernes ya todavia tengo tiene hay nombre correo bien estoy quiero puede esto eso ese "
        "ahora en contestar hasta luego adios danado danada si tienda estufa correcto llamo"
    ),
    Language.PT: _words(
        "o e meu minha meus minhas nao ola obrigado obrigada voce estou muito muita chegou "
        "chegaram recebi ainda preciso dele dela sexta um uma com isso esse essa tambem quero "
        "tenho entao tchau tudo certo pode enviar foi ja na da das ao aos em ate vazando "
        "fogareiro barraca sim correto cobrado vezes quanto tempo tamanho mandaram "
        # TASK-075: "Oi, vocês enviam…?", "a lanterna chegou quebrada, item danificado"
        "oi voces vcs enviam veio quebrada quebrado quebrou danificado danificada rasgada "
        "rasgado amassado amassada baixa lanterna"
    ),
}
# Matched with accents: unaccented, these words belong to another language too.
_ACCENTED_MARKERS: dict[Language, frozenset[str]] = {
    Language.ES: _words("la más"),
    Language.PT: _words("é à urgência média"),
}
# Languages this app doesn't speak: a turn that reads as one of them is "not sure", so the
# conversation keeps its language instead of a near neighbour's ("la tente" is not Spanish;
# TASK-075).
_FOREIGN_MARKERS: frozenset[str] = _words(
    "bonjour merci je j est les une des du ma mon mes commande arrivee pas avec pour vous nous "
    "sont tres oui non endommage endommagee dechiree moyenne urgence aujourd hui demain "
    "le et aussi voudrais remboursement sil plait cassee sac "
    "guten tag danke ich bin ist nicht und meine bestellung kaputt dringend "
    "buongiorno ciao grazie il mio ordine arrivato rotto ho domanda sul"
)
_ACCENT_CUES: dict[Language, str] = {Language.ES: "ñ¿¡", Language.PT: "ãõç"}
ACCENT_CUE_WEIGHT = 2
MIN_SCORE = 2  # marker hits a language needs before a turn is called for it
# Voice: Whisper's language is trusted on a turn with at least this many words (the order number's
# "NG" not counted); on "ok" its guess is noise.
MIN_WORDS_FOR_HEARD_LANGUAGE = 2
_ORDER_PREFIX = "ng"
_WORD = re.compile(r"[^\W\d_]+")


def supported(code: str | None) -> Language | None:
    """The language for a code such as "es", or None for one this app doesn't speak ("fr")."""
    return Language(code) if code in SUPPORTED else None


def _plain(word: str) -> str:
    return unicodedata.normalize("NFKD", word).encode("ascii", "ignore").decode()


def _score(text: str, language: Language) -> int:
    words = _WORD.findall(text)
    hits = sum(
        1
        for word in words
        if _plain(word) in _MARKERS[language] or word in _ACCENTED_MARKERS.get(language, ())
    )
    cues = _ACCENT_CUES.get(language, "")
    return hits + (ACCENT_CUE_WEIGHT if any(c in text for c in cues) else 0)


def detect_language(text: str) -> Language | None:
    """The language this text is clearly written in, or None when it isn't clear."""
    lowered = unicodedata.normalize("NFC", text.lower())
    lowered = re.sub(r"[\w.+%-]+@[\w.-]+|\b(?:ng|tkt)-[a-z0-9]+\b", " ", lowered)
    # These short first-person complaints contain only one language-specific word.
    if re.fullmatch(r"\s*estou\s+frustrad[oa][.! ]*", lowered):
        return Language.PT
    if re.fullmatch(r"\s*estoy\s+frustrad[oa][.! ]*", lowered):
        return Language.ES
    ranked = sorted(((_score(lowered, lang), lang) for lang in Language), reverse=True)
    (best, language), (runner_up, _) = ranked[0], ranked[1]
    foreign = sum(1 for word in _WORD.findall(lowered) if _plain(word) in _FOREIGN_MARKERS)
    if foreign and foreign >= best:
        return None
    threshold = 1 if len(_WORD.findall(lowered)) >= 4 else MIN_SCORE
    if best >= threshold and best - runner_up >= threshold:
        return language
    return None


def _word_count(text: str) -> int:
    return sum(1 for word in _WORD.findall(text.lower()) if word != _ORDER_PREFIX)


def turn_language(text: str, *, heard_as: str | None = None) -> Language | None:
    """The language this customer turn shows: Whisper's language (`heard_as`) when it is
    supported and the turn has enough words, else the text's clear language, else None."""
    heard = supported(heard_as)
    if heard is not None and _word_count(text) >= MIN_WORDS_FOR_HEARD_LANGUAGE:
        return heard
    return detect_language(text)


def next_language(current: str, text: str, *, heard_as: str | None = None) -> Language:
    """The conversation language after this customer turn: the turn's language, or the current
    one when the turn doesn't clearly show one (sticky)."""
    return turn_language(text, heard_as=heard_as) or supported(current) or DEFAULT_LANGUAGE
