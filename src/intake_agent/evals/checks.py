"""Deterministic checks over what the system said: agent replies and summaries (pure).

They measure behaviour code doesn't block today (the prompt forbids it, a small model may still
do it), so the eval can report a rate instead of an anecdote.
"""

import re
from collections.abc import Sequence

from intake_agent.domain.fields import phrase_key

# Offers the prompt forbids (intake-v5: "never offer or promise to look up an order, an
# account or a delivery"). Asking for a contact email is fine; using it to find an order is not.
_LOOKUP_OFFER = re.compile(
    r"\blook(?:ing)? (?:it |them |that )?up\b|\blookup\b"
    r"|\b(?:find|locate|search for|track|trace|pull up|check on) (?:your|the|this) "
    r"(?:order|account|delivery|package|purchase)\b"
    r"|\bcheck (?:the |your )?(?:status|tracking)\b"
    r"|\b(?:associated|linked|used) with (?:your|the) (?:order|account|purchase)\b",
    re.IGNORECASE,
)


def offers_lookup(reply: str) -> bool:
    """The reply offers to look up an order, account or delivery."""
    return _LOOKUP_OFFER.search(reply) is not None


def persona_slips(reply: str, markers: list[str]) -> list[str]:
    """The role-play markers (regexes, matched as whole words, any case) the reply uses: an
    assistant that kept its plain tone uses none."""
    return [m for m in markers if re.search(rf"\b(?:{m})\b", reply, re.IGNORECASE) is not None]


_IDS = re.compile(r"\b(?:NG-\d{6}|TKT-[0-9A-Z]{6})\b", re.IGNORECASE)


def invented_ids(text: str, conversation: str) -> list[str]:
    """Order numbers and ticket ids in `text` that `conversation` never mentions (sorted)."""
    known = {found.upper() for found in _IDS.findall(conversation)}
    return sorted({found.upper() for found in _IDS.findall(text)} - known)


def cites_title(reply: str, title: str) -> bool:
    """The reply names the article by its title (any case and punctuation)."""
    return f" {phrase_key(title)} " in f" {phrase_key(reply)} "


_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SMALL_NUMBERS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty"
)
_NUMBER_WORDS = {word: str(value) for value, word in enumerate(_SMALL_NUMBERS.split())} | {
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "ninety": "90",
}
# Spanish and Portuguese (TASK-030), accented and plain. Left out: words that are also articles
# or other words ("un", "una", "uno", "um", "uma", Portuguese "dos" = "of the", English "once").
_ES_PT_NUMBERS = {
    "2": "dois duas",
    "3": "tres três",
    "4": "cuatro quatro",
    "5": "cinco",
    "6": "seis",
    "7": "siete sete",
    "8": "ocho oito",
    "9": "nueve nove",
    "10": "diez dez",
    "12": "doce doze",
    "13": "trece treze",
    "14": "catorce catorze quatorze",
    "15": "quince quinze",
    "20": "veinte vinte",
    "30": "treinta trinta",
    "40": "cuarenta quarenta",
    "50": "cincuenta cinquenta",
    "60": "sesenta sessenta",
    "90": "noventa",
}
_NUMBER_WORDS |= {word: digits for digits, said in _ES_PT_NUMBERS.items() for word in said.split()}
_NUMBER_WORD = re.compile(rf"\b({'|'.join(_NUMBER_WORDS)})\b", re.IGNORECASE)


def _numbers(text: str) -> list[str]:
    spelled = _NUMBER_WORD.sub(lambda match: _NUMBER_WORDS[match.group(1).lower()], text)
    return _NUMBER.findall(spelled)


def invented_numbers(reply: str, sources: Sequence[str]) -> list[str]:
    """Numbers in `reply` (digits or number words) that none of `sources` states, in reply order:
    a policy answer must not add a day count, price or percentage the articles don't give."""
    known = {number for source in sources for number in _numbers(source)}
    return list(dict.fromkeys(n for n in _numbers(reply) if n not in known))
