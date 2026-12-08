"""Replies code writes itself, from state alone: the read-back and the closing lines.

The read-back gates `submit_ticket`, so its wording can't be left to the model: every value is
said in customer words taken from the field specs (never a raw enum value) and the inferred
category and urgency are confirmed explicitly. Every line is written in the conversation language
from the catalog in `agent/messages.py` (en / es / pt). Pure code.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import date

from intake_agent.agent.messages import MONTHS, Line, field_words, line, say_value
from intake_agent.domain.fields import FIELD_SPECS, FieldName, phrase_key
from intake_agent.domain.intake_state import CloseReason
from intake_agent.domain.language import DEFAULT_LANGUAGE, Language, supported
from intake_agent.domain.memory import MemoryEntry
from intake_agent.domain.ticket import TicketDraft

CONFIRM_QUESTION = line(Line.CONFIRM_QUESTION, DEFAULT_LANGUAGE)


def _say(draft: TicketDraft, field: FieldName, language: str) -> str:
    value = getattr(draft, field.value)
    return "" if value is None else say_value(field, str(value), language)


READ_BACK_OPENING = line(Line.READ_BACK_OPENING, DEFAULT_LANGUAGE)
# Code's own read-back phrases, in every language: a model reply using one is imitating it.
_READ_BACK_MARKERS = tuple(
    phrase_key(text)
    for language in Language
    for text in (
        line(Line.READ_BACK_OPENING, language),
        line(Line.READ_BACK_PUT_DOWN, language).split("{")[0],
    )
)


def read_back(draft: TicketDraft, language: str = DEFAULT_LANGUAGE) -> str:
    """The ticket read back in the conversation language; values in customer words, the
    description as the customer said it."""
    description = _say(draft, FieldName.DESCRIPTION, language)
    stop = "" if description[-1:] in ".!?" else "."
    parts = [
        line(Line.READ_BACK_OPENING, language),
        line(Line.READ_BACK_ORDER, language, order=_say(draft, FieldName.ORDER_NUMBER, language)),
        line(Line.READ_BACK_WHAT, language, description=description) + stop,
        line(
            Line.READ_BACK_PUT_DOWN,
            language,
            category=_say(draft, FieldName.CATEGORY, language),
            urgency=_say(draft, FieldName.URGENCY, language),
        ),
    ]
    if draft.customer_name:
        name = _say(draft, FieldName.CUSTOMER_NAME, language)
        parts.append(line(Line.READ_BACK_NAME, language, name=name))
    if draft.contact_email:
        email = _say(draft, FieldName.CONTACT_EMAIL, language)
        parts.append(line(Line.READ_BACK_EMAIL, language, email=email))
    parts.append(line(Line.CONFIRM_QUESTION, language))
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
    reason: CloseReason,
    *,
    missing: Sequence[FieldName],
    ticket_id: str | None,
    language: str = DEFAULT_LANGUAGE,
    added: Mapping[FieldName, str] | None = None,
) -> str:
    """The last thing the customer hears, stating why the conversation ends. `added`: optional
    values the customer gave with their yes (no read-back of them), confirmed first (TASK-031)."""
    if reason is CloseReason.CONFIRMED:
        if ticket_id is None:
            raise ValueError("a confirmed close needs the ticket id")
        spelled = _spell(ticket_id)
        closing = line(Line.CLOSING_CONFIRMED, language, ticket_id=ticket_id, spelled=spelled)
        return " ".join([*_added_lines(added or {}, language), closing])
    if reason is CloseReason.HUMAN_REVIEW:
        return line(Line.REVIEW_LOCAL, language)
    if reason is CloseReason.MODEL_FAILURE:
        return line(Line.MODEL_FAILURE_GOODBYE, language)
    why = line(_WHY_WE_STOP[reason], language)
    return f"{why} {_what_is_saved(missing, language)} {line(Line.GOODBYE, language)}"


MODEL_FAILURE_GOODBYE = line(Line.MODEL_FAILURE_GOODBYE, DEFAULT_LANGUAGE)


def _added_lines(added: Mapping[FieldName, str], language: str) -> list[str]:
    lines = []
    if FieldName.CUSTOMER_NAME in added:
        lines.append(line(Line.CLOSING_ADDED_NAME, language, name=added[FieldName.CUSTOMER_NAME]))
    if FieldName.CONTACT_EMAIL in added:
        email = added[FieldName.CONTACT_EMAIL]
        lines.append(line(Line.CLOSING_ADDED_EMAIL, language, email=email))
    return lines


_WHY_WE_STOP: dict[CloseReason, Line] = {
    CloseReason.REASK_CAP: Line.STOP_REASK_CAP,
    CloseReason.TURN_CAP: Line.STOP_TURN_CAP,
    CloseReason.LLM_CALL_CAP: Line.STOP_LLM_CALL_CAP,
    CloseReason.CANNOT_PROVIDE: Line.STOP_CANNOT_PROVIDE,
    CloseReason.OUT_OF_SCOPE: Line.STOP_OUT_OF_SCOPE,
    CloseReason.CUSTOMER_LEFT: Line.STOP_CUSTOMER_LEFT,
    CloseReason.INPUT_ENDED: Line.STOP_CUSTOMER_LEFT,
}


def _what_is_saved(missing: Sequence[FieldName], language: str) -> str:
    if not missing:
        return line(Line.SAVED_NOT_CONFIRMED, language)
    labels = [field_words(field, language).label for field in missing]
    and_ = line(Line.LIST_AND, language)
    named = labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} {and_} {labels[-1]}"
    return line(Line.SAVED_MISSING, language, named=named)


# Identifiers the model may copy from the prompt or tool results: snake_case enum values and field
# names. Single English words such as "high" or "billing" read fine in an English reply and are
# left alone there; in a Spanish or Portuguese reply they are English, so they are translated too.
_IDENTIFIERS: dict[str, FieldName] = {
    **{spec.name.value: spec.name for spec in FIELD_SPECS if "_" in spec.name.value},
    **{value: spec.name for spec in FIELD_SPECS for value in spec.value_labels},
}
_SNAKE_CASE = [name for name in _IDENTIFIERS if "_" in name]


def _pattern(names: list[str]) -> re.Pattern[str]:
    return re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")


_IDENTIFIER = _pattern(_SNAKE_CASE)
_ANY_IDENTIFIER = _pattern(list(_IDENTIFIERS))


def _customer_words(identifier: str, language: str) -> str:
    field = _IDENTIFIERS[identifier]
    if identifier == field.value:
        return field_words(field, language).label
    return say_value(field, identifier, language)


_EMPHASIS = re.compile(r"(\*\*|__)(\S(?:.*?\S)?)\1|(?<![\w*])\*(\S(?:[^*]*?\S)?)\*(?![\w*])")


def without_markdown(text: str) -> str:
    """'**alta**' → 'alta', '*high*' → 'high': the page shows replies as plain text and the voice
    reads them aloud (TASK-050). A lone asterisk ("NG-123456 * 2") stays."""
    return _EMPHASIS.sub(lambda m: m.group(2) or m.group(3), text)


def humanise(text: str, language: str = DEFAULT_LANGUAGE) -> str:
    """'damaged_item' → 'a damaged item', 'order_number' → 'order number' in a model reply, in
    the conversation language."""
    pattern = _IDENTIFIER if supported(language) in (None, Language.EN) else _ANY_IDENTIFIER
    return pattern.sub(lambda match: _customer_words(match.group(1), language), text)


# What may follow a reply's last sentence: closing quotes and brackets, markdown emphasis.
_TRAILING = "\"'\u201d\u2019\u00bb)]*_ \t\n"
_SENTENCE_END = ".!?\u2026"


def looks_cut_off(text: str) -> bool:
    """The reply stops mid-sentence: no closing punctuation ("¿En qué puedo ayud", "the
    urgency is", "Desconozco el tiempo;"), or a Spanish "¿" / "¡" never closed. Seen live on a
    hosted fallback model (TASK-053). An emoji or other symbol at the end counts as an ending."""
    body = text.rstrip(_TRAILING)
    if not body:
        return False
    last = body[-1]
    if last in _SENTENCE_END:
        return any(body.rfind(opened) > body.rfind(closed) for opened, closed in ("¿?", "¡!"))
    return last.isalnum() or last in ",;:-\u2013\u2014(/"


# "has been created", "is now logged", "I've submitted": only code may say the ticket exists.
# Spanish and Portuguese: "ha sido creado", "he enviado", "foi criado", "já enviei". Matched on the
# reply without accents.
_DONE = r"(created|submitted|filed|logged|opened|registered)"
_HECHO = r"(cread[oa]|enviad[oa]|presentad[oa]|abiert[oa]|generad[oa])"
_FEITO = r"(criad[oa]|enviad[oa]|abert[oa]|gerad[oa])"
_SUBMIT_CLAIM = re.compile(
    rf"\b(has been|have been|is now|was|is|'s)\s+{_DONE}\b"
    rf"|\b(i've|i have|we've|we have)\s+(now\s+)?{_DONE}\b"
    rf"|\b(ha sido|han sido|fue|esta|quedo|ya esta)\s+{_HECHO}\b"
    rf"|\b(he|hemos|ya he)\s+{_HECHO}\b"
    rf"|\b(foi|foram|esta|ja foi|ja esta)\s+{_FEITO}\b"
    r"|\b(criei|enviei|gerei)\b",
    re.IGNORECASE,
)


def claims_submitted(text: str) -> bool:
    """True when a reply says the ticket already exists (the model must never say that)."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return _SUBMIT_CLAIM.search(plain) is not None


def recall_line(contact: MemoryEntry, *, today: date, language: str, ask: bool) -> str:
    """An earlier contact memory recalled (PRD 005): when, the ticket and what it was about (never
    a name or email), then, with `ask`, whether this conversation is about the same issue. What it
    was about is said only when the customer gave that contact's email too (TASK-024)."""
    when = _when(contact.closed_at.date(), today, language)
    issue = contact.issue if contact.email_matched else ""
    if contact.ticket_id is not None and contact.category is not None and not issue:
        category = say_value(FieldName.CATEGORY, contact.category, language)
        said = line(
            Line.RECALL_TICKET_SHORT,
            language,
            when=when,
            category=category,
            ticket_id=contact.ticket_id,
        )
    elif contact.ticket_id is not None and contact.category is not None:
        category = say_value(FieldName.CATEGORY, contact.category, language)
        said = line(
            Line.RECALL_TICKET,
            language,
            when=when,
            category=category,
            ticket_id=contact.ticket_id,
            issue=contact.issue,
        )
    elif issue:
        said = line(Line.RECALL_UNFINISHED, language, when=when, issue=issue)
    else:
        said = line(Line.RECALL_UNFINISHED_BLANK, language, when=when)
    question = Line.RESUME_QUESTION if contact.ticket_id is None else Line.RECALL_QUESTION
    return f"{said} {line(question, language)}" if ask else said


def _when(day: date, today: date, language: str) -> str:
    if day == today:
        return line(Line.WHEN_TODAY, language)
    month = MONTHS[supported(language) or Language.EN][day.month - 1]
    return line(Line.WHEN_DATE, language, day=str(day.day), month=month)
