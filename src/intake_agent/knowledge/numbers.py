"""Numeric claims in policy answers, shared by intake and evaluation."""

import re
from collections.abc import Sequence

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_SMALL_NUMBERS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty"
)
_NUMBER_WORDS = {word: str(value) for value, word in enumerate(_SMALL_NUMBERS.split())} | {
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "seventy": "70",
    "eighty": "80",
    "ninety": "90",
    "hundred": "100",
    "thousand": "1000",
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
    "70": "setenta",
    "80": "ochenta oitenta",
    "90": "noventa",
    "100": "cien ciento cem cento",
    "1000": "mil",
}
_NUMBER_WORDS |= {word: digits for digits, said in _ES_PT_NUMBERS.items() for word in said.split()}
_NUMBER_WORDS.update(
    {
        "onze": "11",
        "dieciséis": "16",
        "dieciseis": "16",
        "dezesseis": "16",
        "diecisiete": "17",
        "dezessete": "17",
        "dieciocho": "18",
        "dezoito": "18",
        "diecinueve": "19",
        "dezenove": "19",
    }
)
for value, word in enumerate(
    [
        "veintiuno",
        "veintidós",
        "veintitrés",
        "veinticuatro",
        "veinticinco",
        "veintiséis",
        "veintisiete",
        "veintiocho",
        "veintinueve",
    ],
    start=21,
):
    _NUMBER_WORDS[word] = str(value)

_UNITS = {word: int(n) for word, n in _NUMBER_WORDS.items() if 0 < int(n) < 10}
_UNITS.update({"uno": 1, "um": 1, "uma": 1, "dos": 2})
_TENS = [word for word, n in _NUMBER_WORDS.items() if 20 <= int(n) <= 90 and int(n) % 10 == 0]
_COMPOUND = re.compile(rf"\b({'|'.join(_TENS)})(?:-| (?:[ey] )?)({'|'.join(_UNITS)})\b", re.I)
# In isolation these also act as articles or non-numeric words in another supported language.
_BEFORE_UNIT = re.compile(
    r"\b(dos|once|un[oa]?|um[a]?) (?=(?:d[ií]as?|horas?|semanas?|mes(?:es)?|a[nñ]os?)\b)", re.I
)
_NUMBER_WORD = re.compile(rf"\b({'|'.join(_NUMBER_WORDS)})\b", re.IGNORECASE)


def _numbers(text: str) -> list[str]:
    text = _COMPOUND.sub(
        lambda m: str(int(_NUMBER_WORDS[m[1].lower()]) + _UNITS[m[2].lower()]), text
    )
    text = _BEFORE_UNIT.sub(lambda m: {"dos": "2", "once": "11"}.get(m[1].lower(), "1") + " ", text)
    spelled = _NUMBER_WORD.sub(lambda match: _NUMBER_WORDS[match.group(1).lower()], text)
    return [n.replace(",", ".") for n in _NUMBER.findall(spelled)]


def invented_numbers(reply: str, sources: Sequence[str]) -> list[str]:
    """Numbers in `reply` (digits or number words) that none of `sources` states, in reply order:
    a policy answer must not add a day count, price or percentage the articles don't give."""
    known = {number for source in sources for number in _numbers(source)}
    return list(dict.fromkeys(n for n in _numbers(reply) if n not in known))
