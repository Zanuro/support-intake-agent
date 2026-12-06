"""What a closed conversation leaves for the next one (PRD 005): a small note, not the transcript.

The note is keyed by the identifiers the customer gave and code accepted (order number, contact
email) in their normalised form; the store only ever sees those keys hashed (`memory.keys`). The
note itself holds no name, email or order number: the one-line issue is scrubbed. Pure code.
"""

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import Category, FieldName, Urgency
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.ticket import TicketDraft

# The identifiers a note is filed under, in the order they are looked up.
KEY_FIELDS: tuple[FieldName, ...] = (FieldName.ORDER_NUMBER, FieldName.CONTACT_EMAIL)
EMAIL_KEY_PREFIX = f"{FieldName.CONTACT_EMAIL.value}:"
ISSUE_MAX_CHARS = 80
SCRUBBED = "…"

_EMAIL = re.compile(r"\S+@\S+")
_ORDER_NUMBER = re.compile(r"\bn\s*g\s*-?\s*\d{6}\b|\b\d{6}\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_REPEATED = re.compile(rf"{SCRUBBED}(\s*{SCRUBBED})+")


class MemoryEntry(BaseModel):
    """One earlier conversation, as a returning customer's next conversation may recall it."""

    model_config = ConfigDict(frozen=True)

    conversation_id: str
    closed_at: datetime
    status: ConversationStatus
    close_reason: CloseReason | None = None
    ticket_id: str | None = None  # only when the ticket was submitted
    category: Category | None = None
    urgency: Urgency | None = None
    issue: str = ""  # one scrubbed line: what it was about
    language: str = "en"
    missing_fields: list[FieldName] = []  # what an unfinished conversation still lacked
    # TASK-024: the conversation's email as its hashed memory key (never in clear), and, set when
    # recalled, whether the customer now gave that same email. Only a matched contact's issue line
    # is said: an order number alone is weak proof of who is asking.
    email_key: str | None = None
    email_matched: bool = False


def memory_keys(draft: TicketDraft) -> list[str]:
    """`field:value` for each identifier in the draft (accepted values are already normalised)."""
    keys = []
    for field in KEY_FIELDS:
        value = getattr(draft, field.value)
        if value:
            keys.append(f"{field.value}:{value}")
    return keys


def issue_line(description: str | None, *, summary: str | None, name: str | None) -> str:
    """What the conversation was about in one short line: the customer's description, else the
    summary's first sentence; order numbers, emails and the customer's name replaced by "…"."""
    if description and description.strip():
        text = description.strip()
    elif summary and summary.strip():
        text = _SENTENCE_END.split(summary.strip(), maxsplit=1)[0]
    else:
        return ""
    return _shortened(_scrubbed(text, name).rstrip(" .!?;:,"))  # quoted inside a sentence


def _scrubbed(text: str, name: str | None) -> str:
    text = _EMAIL.sub(SCRUBBED, text)
    text = _ORDER_NUMBER.sub(SCRUBBED, text)
    for part in _name_parts(name):
        text = re.sub(rf"\b{re.escape(part)}\b", SCRUBBED, text, flags=re.IGNORECASE)
    text = _REPEATED.sub(SCRUBBED, text)
    return " ".join(text.split())


def _name_parts(name: str | None) -> list[str]:
    """The whole name first, then each word of it."""
    if not name or not name.strip():
        return []
    words = [word for word in name.split() if len(word) > 1]
    return [name.strip(), *words]


def _shortened(text: str) -> str:
    if len(text) <= ISSUE_MAX_CHARS:
        return text
    cut = text[: ISSUE_MAX_CHARS - len(SCRUBBED)]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.-") + SCRUBBED
