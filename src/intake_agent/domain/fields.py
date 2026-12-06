"""Ticket fields: the one place that defines each field and how its raw value is checked.

Each field has a spec (required?, max length, how to ask for it) and a normaliser that turns what
the customer said into the canonical value, or raises `InvalidFieldValueError` with a machine reason
code and a short hint the agent can repeat. Adding a field = an enum member, a normaliser and a
spec here, plus its slot on the draft/ticket models. Pure code, no I/O.
"""

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class FieldName(StrEnum):
    ORDER_NUMBER = "order_number"
    DESCRIPTION = "description"
    CATEGORY = "category"
    URGENCY = "urgency"
    CUSTOMER_NAME = "customer_name"
    CONTACT_EMAIL = "contact_email"


class ReasonCode(StrEnum):
    """Machine-readable rejection reasons, stored in `field_events`."""

    EMPTY = "empty"
    BAD_FORMAT = "bad_format"
    WRONG_LENGTH = "wrong_length"
    UNKNOWN_VALUE = "unknown_value"
    NOT_SPECIFIC = "not_specific"
    TOO_LONG = "too_long"
    NOT_FROM_CUSTOMER = "not_from_customer"  # the customer never said this value
    NOT_STATED = "not_stated"  # the customer said nothing that implies this value (urgency)


class Category(StrEnum):
    SHIPPING_DELAY = "shipping_delay"
    DAMAGED_ITEM = "damaged_item"
    WRONG_ITEM = "wrong_item"
    RETURN_REFUND = "return_refund"
    BILLING = "billing"
    ACCOUNT = "account"
    OTHER = "other"


class Urgency(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class InvalidFieldValueError(ValueError):
    """A proposed value can't be accepted; carries the reason code and a customer-facing hint."""

    def __init__(self, reason_code: ReasonCode, hint: str) -> None:
        super().__init__(f"{reason_code}: {hint}")
        self.reason_code = reason_code
        self.hint = hint


# --- order_number ------------------------------------------------------------------------------

ORDER_NUMBER_HINT = "An order number is NG- followed by 6 digits, for example NG-123456."
ORDER_NUMBER_DIGITS = 6
_DIGIT_WORDS = {
    "zero": "0",
    "oh": "0",
    "o": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}
_ORDER_PREFIX = "ng"
_TOKEN = re.compile(r"[a-z]+|\d+")


def normalise_order_number(raw: str) -> str:
    """'n g one two three four five six', 'ng 123-456', 'NG123456' → 'NG-123456'."""
    tokens = _TOKEN.findall(raw.lower())
    letters = ""
    digits = ""
    for token in tokens:
        if token.isdigit():
            digits += token
        elif token in _DIGIT_WORDS:
            digits += _DIGIT_WORDS[token]
        elif not digits and _ORDER_PREFIX.startswith(letters + token):
            letters += token
        else:
            raise InvalidFieldValueError(ReasonCode.BAD_FORMAT, ORDER_NUMBER_HINT)
    if letters not in ("", _ORDER_PREFIX) or not digits:
        raise InvalidFieldValueError(ReasonCode.BAD_FORMAT, ORDER_NUMBER_HINT)
    if len(digits) != ORDER_NUMBER_DIGITS:
        heard = f"I got {len(digits)} digits ({digits}). "
        raise InvalidFieldValueError(ReasonCode.WRONG_LENGTH, heard + ORDER_NUMBER_HINT)
    return f"NG-{digits}"


ORDER_NUMBER_NOT_HEARD = (
    "I didn't hear that order number from you. Please tell me your order number: NG- followed "
    "by 6 digits."
)


def _digit_runs(text: str) -> list[str]:
    """Digits as the customer said them, typed or spoken: 'n g four five 6, 1-2-3 boots' →
    ['456123']. Any other word, or a new message (line), ends a run, so separate numbers
    don't join."""
    runs = [""]
    for line in text.lower().splitlines():
        runs.append("")
        for token in _TOKEN.findall(line):
            if token.isdigit() or token in _DIGIT_WORDS:
                runs[-1] += _DIGIT_WORDS.get(token, token)
            elif token not in (_ORDER_PREFIX, *_ORDER_PREFIX):
                runs.append("")
    return runs


def check_order_number_heard(value: str, heard: str) -> None:
    """The model may only propose an order number the customer said (typed or spoken)."""
    digits = value.removeprefix("NG-")
    if not any(digits in run for run in _digit_runs(heard)):
        raise InvalidFieldValueError(ReasonCode.NOT_FROM_CUSTOMER, ORDER_NUMBER_NOT_HEARD)


# --- enums with synonyms (category, urgency) ---------------------------------------------------


def phrase_key(text: str) -> str:
    """Lowercase, no accents/apostrophes/punctuation, single spaces: "Hasn't-arrived!" → "hasnt
    arrived". Synonym lookups compare these keys."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    plain = plain.replace("'", "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def _synonym_table[E: StrEnum](enum: type[E], synonyms: Mapping[E, str]) -> dict[str, E]:
    """Phrase key → member. Synonyms are comma-separated; each canonical value maps to itself."""
    table = {phrase_key(member.value): member for member in enum}
    for member, phrases in synonyms.items():
        table.update({phrase_key(phrase): member for phrase in phrases.split(",")})
    return table


# Spanish and Portuguese words are included (accents are stripped before lookup; PRD 003); the
# enum values themselves stay English whatever the conversation language.
_CATEGORY_SYNONYMS = _synonym_table(
    Category,
    {
        Category.SHIPPING_DELAY: "delay, delayed, late, late delivery, not arrived, "
        "hasn't arrived, never arrived, not delivered, lost package, missing package, "
        "retraso, retrasado, no ha llegado, no llego, nunca llego, paquete perdido, "
        "retraso en el envio, atraso, atrasado, nao chegou, nunca chegou, extraviado, "
        "atraso na entrega",
        Category.DAMAGED_ITEM: "damaged, damage, broken, arrived damaged, arrived broken, "
        "defective, faulty, cracked, torn, roto, rota, llego roto, llego rota, danado, danada, "
        "defectuoso, rasgado, articulo danado, quebrado, quebrada, chegou quebrado, danificado, "
        "danificada, defeituoso, estragado, rasgada, item danificado",
        Category.WRONG_ITEM: "wrong product, wrong size, wrong colour, wrong color, "
        "incorrect item, not what i ordered, wrong order, equivocado, producto equivocado, "
        "articulo equivocado, talla equivocada, producto incorrecto, errado, produto errado, "
        "item errado, tamanho errado",
        Category.RETURN_REFUND: "return, refund, money back, exchange, return or refund, "
        "reembolso, devolucion, devolver, devolucion o reembolso, devolucao, "
        "devolucao ou reembolso",
        Category.BILLING: "charge, charged twice, double charged, overcharged, payment, invoice, "
        "cobro, cobro doble, me cobraron dos veces, factura, facturacion, pago, cobranca, "
        "cobranca duplicada, cobrado duas vezes, fatura, pagamento, billing problem, "
        "problema de facturacion, problema de cobranca",
        Category.ACCOUNT: "login, log in, can't log in, password, sign in, cuenta, contrasena, "
        "iniciar sesion, conta, senha, account problem, problema con la cuenta, problema na conta",
        Category.OTHER: "another kind of problem, otro tipo de problema, outro tipo de problema",
    },
)


_URGENCY_SYNONYMS = _synonym_table(
    Urgency,
    {
        Urgency.LOW: "not urgent, no rush, whenever, minor, not important, not very urgent, "
        "not that urgent, baja, urgencia baja, no es urgente, sin prisa, poco urgente, baixa, "
        "urgencia baixa, nao e urgente, sem pressa, pouco urgente",
        Urgency.MEDIUM: "normal, moderate, soon, this week, somewhat urgent, kind of urgent, "
        "media, urgencia media, moderada, algo urgente, mais ou menos urgente",
        Urgency.HIGH: "urgent, asap, as soon as possible, important, quickly, urgente, "
        "fairly urgent, quite urgent, pretty urgent, alta, urgencia alta, bastante urgente, "
        "lo antes posible, cuanto antes, importante, o quanto antes, o mais rapido possivel",
        Urgency.CRITICAL: "emergency, immediately, right now, very urgent, emergencia, critica, "
        "urgencia critica, muy urgente, inmediatamente, muito urgente, imediatamente",
    },
)


# How each value is said to the customer (read-back, closing lines): never the raw enum value.
CATEGORY_LABELS: Mapping[str, str] = {
    Category.SHIPPING_DELAY: "a shipping delay",
    Category.DAMAGED_ITEM: "a damaged item",
    Category.WRONG_ITEM: "a wrong item",
    Category.RETURN_REFUND: "a return or refund",
    Category.BILLING: "a billing problem",
    Category.ACCOUNT: "an account problem",
    Category.OTHER: "another kind of problem",
}
URGENCY_LABELS: Mapping[str, str] = {urgency: f"{urgency} urgency" for urgency in Urgency}


CATEGORY_HINT = f"The category is one of: {', '.join(Category)}."
URGENCY_HINT = f"Urgency is one of: {', '.join(Urgency)}."


# A leading article ("a damaged item", "un artículo dañado", "um item danificado") changes nothing.
ARTICLES = frozenset({"a", "an", "the", "un", "una", "el", "la", "um", "uma", "o"})


def _without_article(key: str) -> str:
    first, _, rest = key.partition(" ")
    return rest if first in ARTICLES and rest else key


def _enum_value[E: StrEnum](raw: str, table: Mapping[str, E], hint: str) -> str:
    key = phrase_key(raw)
    member = table.get(key) or table.get(_without_article(key))
    if member is None:
        raise InvalidFieldValueError(ReasonCode.UNKNOWN_VALUE, hint)
    return member.value


def normalise_category(raw: str) -> str:
    """'broken' / 'arrived damaged' → 'damaged_item'; unknown values are rejected."""
    return _enum_value(raw, _CATEGORY_SYNONYMS, CATEGORY_HINT)


def normalise_urgency(raw: str) -> str:
    """'asap' / 'urgent' → 'high', 'emergency' → 'critical'; unknown values are rejected."""
    return _enum_value(raw, _URGENCY_SYNONYMS, URGENCY_HINT)


def find_phrases[E: StrEnum](key: str, table: Mapping[str, E]) -> list[tuple[int, int, E]]:
    """Every table phrase found in the phrase key `key` on word boundaries, as (first word index,
    end index, member): 'it arrived broken' → [(1, 3, DAMAGED_ITEM), (2, 3, DAMAGED_ITEM)]."""
    words = key.split()
    found = []
    for phrase, member in table.items():
        size = len(phrase.split())
        found += [
            (i, i + size, member)
            for i in range(len(words) - size + 1)
            if " ".join(words[i : i + size]) == phrase
        ]
    return sorted(found, key=lambda hit: hit[:2])


def category_mentions(key: str) -> list[tuple[int, int, Category]]:
    """Category phrases (the synonym table) in a phrase key, with their word spans."""
    return find_phrases(key, _CATEGORY_SYNONYMS)


# Deadline and time-pressure words: with them the customer implies an urgency the agent may
# infer ("I need it for a trip tomorrow" → high; docs/SCOPE.md). Accents are stripped first.
_TIME_PRESSURE_TEXT = (
    "today, tonight, tomorrow, this weekend, weekend, trip, travel, travelling, traveling, "
    "vacation, holiday, flight, deadline, right away, cant wait, cannot wait, hurry, rush, "
    "time sensitive, "
    # Spanish
    "hoy, esta noche, manana, fin de semana, viaje, viajar, vacaciones, vuelo, plazo, "
    "ya mismo, enseguida, de inmediato, no puedo esperar, prisa, "
    # Portuguese
    "hoje, amanha, fim de semana, viagem, viajar, ferias, voo, prazo, ja ja, "
    "agora mesmo, nao posso esperar, pressa"
)
_TIME_PRESSURE = frozenset(phrase_key(p) for p in _TIME_PRESSURE_TEXT.split(","))


def mentions_urgency(said: str) -> bool:
    """True when the customer's words carry an urgency cue: a level word or synonym from the
    urgency table ("low urgency", "asap", "no rush") or a deadline / time-pressure word ("for a
    trip tomorrow", "hoy", "amanhã")."""
    key = phrase_key(said)
    if find_phrases(key, _URGENCY_SYNONYMS):
        return True
    padded = f" {key} "
    return any(f" {phrase} " in padded for phrase in _TIME_PRESSURE)


URGENCY_NOT_STATED = "You haven't told me how urgent it is yet."


def check_urgency_heard(value: str, heard: str) -> None:
    """The model may infer an urgency only from something the customer said about urgency or
    time pressure (TASK-031): a guess from the problem alone ("money back" → high) is refused."""
    if not mentions_urgency(heard):
        raise InvalidFieldValueError(ReasonCode.NOT_STATED, URGENCY_NOT_STATED)


# --- description -------------------------------------------------------------------------------

DESCRIPTION_HINT = "Please describe what happened in a sentence, e.g. which item and what is wrong."
MIN_CONTENT_WORDS = 2
# Words that say nothing about the actual problem; a description needs more than these.
_FILLER_TEXT = (
    "a an the i im me my mine it its is are was be been have has had do does did not no "
    "this that there here with and or but so to of for on in at please hi hello hey help "
    "problem problems issue issues something wrong order item working work works need want "
    "got get thing stuff just really very "
    # Spanish and Portuguese (accents stripped): "tengo un problema", "nao funciona"
    "el la los las un una mi mis es esta tengo tiene hay problema pedido algo mal funciona "
    "ayuda hola por favor con de del que y o pero articulo producto "
    "os as um uma meu minha e tenho tem errado ajuda ola com do da mas nao item produto"
)
_FILLER_WORDS = frozenset(_FILLER_TEXT.split())
# Order-number pieces ("NG", "n g", digits, spoken digits) say nothing about the problem either.
_ORDER_NUMBER_WORDS = frozenset({"number", _ORDER_PREFIX, *_ORDER_PREFIX, *_DIGIT_WORDS})


def _is_content_word(word: str) -> bool:
    return not (word in _FILLER_WORDS or word in _ORDER_NUMBER_WORDS or word.isdigit())


def normalise_description(raw: str) -> str:
    """Kept verbatim (outer whitespace trimmed) once it says more than filler words."""
    content_words = [w for w in phrase_key(raw).split() if _is_content_word(w)]
    if len(content_words) < MIN_CONTENT_WORDS:
        raise InvalidFieldValueError(ReasonCode.NOT_SPECIFIC, DESCRIPTION_HINT)
    return raw.strip()


# --- customer_name, contact_email (optional) ------------------------------------------------

NAME_HINT = "Please tell me the name to put on the ticket."
EMAIL_HINT = "An email address looks like name@example.com."
_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}")


def normalise_customer_name(raw: str) -> str:
    """Free text; surrounding and repeated whitespace removed."""
    return " ".join(raw.split())


def _spoken_email(text: str) -> str:
    """'ana dot silva at example dot com' → 'ana.silva@example.com'."""
    return re.sub(r"\s+at\s+", "@", re.sub(r"\s+dot\s+", ".", text))


def normalise_contact_email(raw: str) -> str:
    """Format check only; lowercased. Spoken 'ana dot silva at example dot com' is accepted."""
    email = raw.strip().lower()
    if "@" not in email:
        email = _spoken_email(email)
    if _EMAIL.fullmatch(email) is None:
        raise InvalidFieldValueError(ReasonCode.BAD_FORMAT, EMAIL_HINT)
    return email


def emails_in(text: str) -> set[str]:
    """Whole typed email addresses in a message, lowercased. Spoken ones are left to the model:
    "reach me at ana dot silva at example dot com" can't be split reliably by code."""
    return {m.group() for m in _EMAIL.finditer(text.lower())}


EMAIL_NOT_HEARD = "I didn't hear that email address from you. What email can we reach you at?"


def check_email_heard(value: str, heard: str) -> None:
    """The model may only propose an email the customer gave (typed or spoken)."""
    said = heard.lower()
    if value not in said and value not in _spoken_email(said):
        raise InvalidFieldValueError(ReasonCode.NOT_FROM_CUSTOMER, EMAIL_NOT_HEARD)


# --- registry ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldSpec:
    name: FieldName
    required: bool
    max_length: int  # of the raw proposed value, so a runaway model can't flood the record
    question: str  # how to ask for the field when no model reply is usable
    hint: str  # what a valid value looks like; used when a value is rejected
    normalise: Callable[[str], str]
    label: str  # how the field is named to the customer, e.g. "order number"
    value_labels: Mapping[str, str] = field(default_factory=dict)  # canonical → customer words
    # Raises NOT_FROM_CUSTOMER when the normalised value isn't in what the customer said (NOT_STATED
    # for an urgency nothing they said implies), so a value the model invented is never stored.
    # None: the field isn't checked this way.
    check_heard: Callable[[str, str], None] | None = None

    def say(self, value: str) -> str:
        """The value as the customer hears it: 'damaged_item' → 'a damaged item'."""
        return self.value_labels.get(value, value)


# In asking order: the agent asks for the first missing required field.
FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec(
        FieldName.ORDER_NUMBER,
        required=True,
        max_length=80,
        question="Could you tell me your order number?",
        hint=ORDER_NUMBER_HINT,
        normalise=normalise_order_number,
        label="order number",
        check_heard=check_order_number_heard,
    ),
    FieldSpec(
        FieldName.DESCRIPTION,
        required=True,
        max_length=2000,
        question="Could you tell me what went wrong?",
        hint=DESCRIPTION_HINT,
        normalise=normalise_description,
        label="description",
    ),
    FieldSpec(
        FieldName.CATEGORY,
        required=True,
        max_length=80,
        question="What kind of problem is it, for example a damaged item or a shipping delay?",
        hint=CATEGORY_HINT,
        normalise=normalise_category,
        label="kind of problem",
        value_labels=CATEGORY_LABELS,
    ),
    FieldSpec(
        FieldName.URGENCY,
        required=True,
        max_length=80,
        question="How urgent is it: low, medium, high or critical?",
        hint=URGENCY_HINT,
        normalise=normalise_urgency,
        label="urgency",
        value_labels=URGENCY_LABELS,
        check_heard=check_urgency_heard,
    ),
    FieldSpec(
        FieldName.CUSTOMER_NAME,
        required=False,
        max_length=100,
        question="What name should I put on the ticket?",
        hint=NAME_HINT,
        normalise=normalise_customer_name,
        label="name",
    ),
    FieldSpec(
        FieldName.CONTACT_EMAIL,
        required=False,
        max_length=254,
        question="What email address can we reach you at?",
        hint=EMAIL_HINT,
        normalise=normalise_contact_email,
        label="email address",
        check_heard=check_email_heard,
    ),
)
SPECS_BY_NAME: dict[FieldName, FieldSpec] = {spec.name: spec for spec in FIELD_SPECS}


def validate(spec: FieldSpec, raw: str) -> str:
    """Checks every field shares (not empty, not too long), then the field's own normaliser."""
    if not raw.strip():
        raise InvalidFieldValueError(ReasonCode.EMPTY, spec.hint)
    if len(raw) > spec.max_length:
        limit = f"That's too long: please keep it under {spec.max_length} characters. "
        raise InvalidFieldValueError(ReasonCode.TOO_LONG, limit + spec.hint)
    return spec.normalise(raw)
