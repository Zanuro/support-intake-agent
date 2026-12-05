"""Replies code writes itself, from state alone: the read-back and the closing lines.

The read-back gates `submit_ticket`, so its wording can't be left to the model: every value is
said in customer words taken from the field specs (never a raw enum value) and the inferred
category and urgency are confirmed explicitly. Pure code.
"""

import re
from collections.abc import Sequence

from intake_agent.domain.fields import FIELD_SPECS, SPECS_BY_NAME, FieldName, phrase_key
from intake_agent.domain.intake_state import CloseReason
from intake_agent.domain.ticket import TicketDraft

CONFIRM_QUESTION = "Is that all correct? Say yes and I'll submit it, or tell me what to change."


def _say(draft: TicketDraft, field: FieldName) -> str:
    value = getattr(draft, field.value)
    return "" if value is None else SPECS_BY_NAME[field].say(str(value))


READ_BACK_OPENING = "Let me read your ticket back."
_READ_BACK_MARKERS = (phrase_key(READ_BACK_OPENING), phrase_key("I've put it down as"))


def read_back(draft: TicketDraft) -> str:
    description = _say(draft, FieldName.DESCRIPTION)
    parts = [
        f"{READ_BACK_OPENING} Order {_say(draft, FieldName.ORDER_NUMBER)}.",
        f'What happened: "{description}"{"" if description[-1:] in ".!?" else "."}',
        f"I've put it down as {_say(draft, FieldName.CATEGORY)}, "
        f"with {_say(draft, FieldName.URGENCY)}.",
    ]
    if draft.customer_name:
        parts.append(f"Name: {_say(draft, FieldName.CUSTOMER_NAME)}.")
    if draft.contact_email:
        parts.append(f"Email: {_say(draft, FieldName.CONTACT_EMAIL)}.")
    parts.append(CONFIRM_QUESTION)
    return " ".join(parts)


def imitates_read_back(text: str) -> bool:
    """True when a model reply is written like the read-back. Only code reads the ticket back:
    a model-written one can state values the ticket doesn't hold, and a yes would confirm them."""
    said = phrase_key(text)
    return any(marker in said for marker in _READ_BACK_MARKERS)


def _spell(ticket_id: str) -> str:
    """'TKT-7K3Q2M' → 'T K T, 7 K 3 Q 2 M': easy to say and to write down."""
    return ", ".join(" ".join(part) for part in ticket_id.split("-"))


def closing_line(
    reason: CloseReason, *, missing: Sequence[FieldName], ticket_id: str | None
) -> str:
    """The last thing the customer hears, stating why the conversation ends."""
    if reason is CloseReason.CONFIRMED:
        if ticket_id is None:
            raise ValueError("a confirmed close needs the ticket id")
        return (
            f"Thank you, your ticket is submitted. Your ticket number is {ticket_id}, "
            f"that's {_spell(ticket_id)}. Our support team will follow up. Goodbye!"
        )
    if reason is CloseReason.MODEL_FAILURE:
        return MODEL_FAILURE_GOODBYE
    return f"{_WHY_WE_STOP[reason]} {_what_is_saved(missing)} Goodbye!"


MODEL_FAILURE_GOODBYE = (
    "I'm sorry, I'm having technical problems and can't continue right now, so I'll stop here. "
    "What you've told me so far is saved, but no ticket was submitted. Please try again a "
    "little later. Goodbye!"
)


_WHY_WE_STOP: dict[CloseReason, str] = {
    CloseReason.REASK_CAP: "I'm sorry, I still couldn't get what I need, so I'll stop here.",
    CloseReason.TURN_CAP: "We've been at this for a while, so I'll stop here.",
    CloseReason.LLM_CALL_CAP: "Sorry, I'm having technical trouble with this conversation, "
    "so I'll stop here.",
    CloseReason.CANNOT_PROVIDE: "No problem, we can stop here.",
    CloseReason.OUT_OF_SCOPE: "That isn't something I can file as a support ticket, "
    "so I'll stop here.",
    CloseReason.CUSTOMER_LEFT: "Okay, we'll stop here.",
    CloseReason.INPUT_ENDED: "Okay, we'll stop here.",
}


def _what_is_saved(missing: Sequence[FieldName]) -> str:
    if not missing:
        return "Your details are saved, but the ticket was not confirmed, so it is not submitted."
    labels = [SPECS_BY_NAME[field].label for field in missing]
    named = labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}"
    return (
        f"What you've told me so far is saved, but it is not submitted yet. The ticket still "
        f"needs: {named}. Please contact us again when you have it."
    )


# Identifiers the model may copy from the prompt or tool results: snake_case enum values and field
# names. Single words such as "high" or "billing" read fine and are left alone.
_IDENTIFIER_LABELS = [
    *((spec.name.value, spec.label) for spec in FIELD_SPECS),
    *(pair for spec in FIELD_SPECS for pair in spec.value_labels.items()),
]
_CUSTOMER_WORDS: dict[str, str] = {name: label for name, label in _IDENTIFIER_LABELS if "_" in name}
_IDENTIFIER = re.compile(r"\b(" + "|".join(map(re.escape, _CUSTOMER_WORDS)) + r")\b")


def humanise(text: str) -> str:
    """'damaged_item' → 'a damaged item', 'order_number' → 'order number' in a model reply."""
    return _IDENTIFIER.sub(lambda match: _CUSTOMER_WORDS[match.group(1)], text)


# "has been created", "is now logged", "I've submitted": only code may say the ticket exists.
_DONE = r"(created|submitted|filed|logged|opened|registered)"
_SUBMIT_CLAIM = re.compile(
    rf"\b(has been|have been|is now|was|is|'s)\s+{_DONE}\b"
    rf"|\b(i've|i have|we've|we have)\s+(now\s+)?{_DONE}\b",
    re.IGNORECASE,
)


def claims_submitted(text: str) -> bool:
    """True when a reply says the ticket already exists (the model must never say that)."""
    return _SUBMIT_CLAIM.search(text) is not None
