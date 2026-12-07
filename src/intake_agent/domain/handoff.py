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


def review_intent(text: str) -> ReviewIntent | None:
    for clause in re.split(r"[.!?;,]|\b(?:but|pero|mas)\b", text, flags=re.IGNORECASE):
        words = phrase_key(clause.replace("\u2019", "'"))
        if _NEGATIVE.search(words):
            continue
        if _REQUEST.search(words) or words in {
            "human please",
            "human agent please",
            "agent please",
        }:
            return ReviewIntent.REQUEST
    if _FRUSTRATION.search(phrase_key(text.replace("\u2019", "'"))):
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
    return None


def review_reference(conversation_id: str) -> str:
    digest = hashlib.sha256(f"nimbus-review:{conversation_id}".encode()).hexdigest()
    return f"REV-{digest[:16].upper()}"
