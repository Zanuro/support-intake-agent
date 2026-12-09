"""Recognize explicit handoff requests and first-person frustration in supported languages."""

import hashlib
import re
from enum import StrEnum

from intake_agent.domain.fields import phrase_key


class ReviewIntent(StrEnum):
    REQUEST = "request"
    FRUSTRATION = "frustration"


_REQUEST = re.compile(
    r"\b(?:speak (?:with|to)|talk (?:with|to)|connect me (?:with|to)|transfer me to|"
    r"(?:can|could) i (?:get|speak to)|i (?:need|want)|hablar con|"
    r"pasame con|falar com|me passe para) "
    r"(?:(?:a|an|un|una|um|uma|real|live|human|support|customer service) )*"
    r"(?:human|person|agent|representative|persona|agente|atendente|pessoa)\b"
)
_NEGATIVE = re.compile(r"\b(?:not|dont|do not|never|no quiero|no necesito|nao quero|nao preciso)\b")
_FRUSTRATION = re.compile(
    r"\b(?:(?:im|i am|i feel|this is|estoy|me siento|estou|isso e|esto es) "
    r"(?:(?:so|really|very|extremely|muy|muito|bem|tan) )*"
    r"(?:frustrated|frustrating|unacceptable|ridiculous|fed up|furious|"
    r"frustrad[oa]|frustrante|harto|harta|farto|farta)|"
    r"ive had enough|estou de saco cheio|ya estoy hart[oa])\b"
)


# Direct complaints about the conversation itself warrant an offer on the first mention.
_CONVERSATION_COMPLAINT = re.compile(
    r"^(?:why (?:do i have to|must i) repeat (?:myself|this)|"
    r"(?:this is the (?:second|third) time (?:i|ive) (?:had to explain|explained) (?:it|this)|"
    r"es la (?:segunda|tercera) vez que (?:lo explico|te lo digo)|"
    r"e a (?:segunda|terceira) vez que (?:explico isso|te digo isso))|"
    r"(?:we are|were) going (?:around )?in circles|this is getting me nowhere|"
    r"por que (?:tengo que|debo) repetir(?:lo|me| esto)|estamos dando vueltas|"
    r"por que (?:eu )?(?:tenho que|preciso) repetir (?:isso|tudo)|estamos andando em circulos)"
    r"(?: again| otra vez| de novo)?$"
)
_REMINDER = re.compile(
    r"^(?:i(?:ve)? already (?:explained (?:this|that|it)|told you(?: (?:this|that))?)|"
    r"(?:yo )?ya (?:(?:se|te) lo (?:explique|dije)|explique (?:esto|eso))|"
    r"(?:eu )?ja (?:expliquei (?:isso|isto)|(?:te|lhe) disse (?:isso|isto)))$"
)


def _reminder(text: str) -> bool:
    return any(
        _REMINDER.fullmatch(phrase_key(clause.replace("\u2019", "'")))
        for clause in re.split(r"[.!?;,]", text)
    )


def review_intent(text: str, previous: tuple[str, ...] = ()) -> ReviewIntent | None:
    complaint = False
    for clause in re.split(r"[.!?;,]|\b(?:but|pero|mas)\b", text, flags=re.IGNORECASE):
        words = phrase_key(clause.replace("\u2019", "'"))
        request = _REQUEST.search(words) or words in {
            "human please",
            "human agent please",
            "agent please",
        }
        if request and not _NEGATIVE.search(words):
            return ReviewIntent.REQUEST
        if _FRUSTRATION.search(words) or _CONVERSATION_COMPLAINT.fullmatch(words):
            complaint = True
    if complaint:
        return ReviewIntent.FRUSTRATION
    if _reminder(text):
        for earlier in reversed(previous[-3:]):
            if review_answer(earlier) is False:
                break
            if _reminder(earlier):
                return ReviewIntent.FRUSTRATION
    return None


def review_answer(text: str) -> bool | None:
    words = phrase_key(text)
    if "?" in text:
        return None
    if words in {
        "yes",
        "yes please",
        "yes please do",
        "sure",
        "ok",
        "okay",
        "si",
        "si por favor",
        "sim",
        "sim por favor",
        "claro",
    }:
        return True
    if words in {
        "no",
        "no thanks",
        "no thank you",
        "no gracias",
        "nao",
        "nao obrigado",
        "nao obrigada",
        "continue",
        "continuar",
        "keep going",
    }:
        return False
    # A no followed by more words ("no, just finish the ticket", "não, pode continuar"; TASK-075).
    # A request for a person is read first (`review_intent`), so "no, I want a human" never
    # reaches this.
    if phrase_key(re.split(r"[,.!;:]", text, maxsplit=1)[0]) in _DECLINE_OPENERS:
        return False
    return None


_DECLINE_OPENERS = frozenset(
    {
        "no",
        "nope",
        "nah",
        "no thanks",
        "no thank you",
        "no gracias",
        "nao",
        "nao obrigado",
        "nao obrigada",
        "no no",
    }
)


def review_reference(conversation_id: str) -> str:
    digest = hashlib.sha256(f"nimbus-review:{conversation_id}".encode()).hexdigest()
    return f"REV-{digest[:16].upper()}"
