"""Ticket domain: the only code that accepts values into the ticket draft (ADR-A).

The LLM proposes values; `apply` normalises and validates them and returns the new draft plus a
result per proposed field. Pure functions, no I/O.
"""

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

ORDER_NUMBER_PATTERN = re.compile(r"NG-?(\d{6})")
ORDER_NUMBER_HINT = "An order number is NG- followed by 6 digits, for example NG-123456."


class FieldName(StrEnum):
    ORDER_NUMBER = "order_number"


REQUIRED_FIELDS: tuple[FieldName, ...] = (FieldName.ORDER_NUMBER,)


class ReasonCode(StrEnum):
    """Machine-readable rejection reasons, stored in `field_events`."""

    EMPTY = "empty"
    BAD_FORMAT = "bad_format"


class TicketDraft(BaseModel):
    """Values accepted so far. Only `apply` produces new drafts."""

    model_config = ConfigDict(frozen=True)

    order_number: str | None = None


class Ticket(BaseModel):
    """A complete ticket: every required field holds an accepted value."""

    model_config = ConfigDict(frozen=True)

    ticket_id: str
    order_number: str


class IncompleteTicketError(ValueError):
    """Raised when a ticket is built from a draft that still misses required fields."""


class ProposedValues(BaseModel):
    """Values the model proposes in one `update_ticket` call; untrusted until applied."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_number: str | None = None


class FieldResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: FieldName
    proposed: str
    accepted: bool
    value: str | None = None
    reason_code: ReasonCode | None = None
    hint: str | None = None


def apply(draft: TicketDraft, proposed: ProposedValues) -> tuple[TicketDraft, list[FieldResult]]:
    """Validate each proposed value; accepted ones replace the draft value, rejected ones don't."""
    if proposed.order_number is None:
        return draft, []
    result = _validate_order_number(proposed.order_number)
    if result.accepted:
        draft = draft.model_copy(update={"order_number": result.value})
    return draft, [result]


def _validate_order_number(raw: str) -> FieldResult:
    compact = "".join(raw.split()).upper()
    if not compact:
        return _rejected(FieldName.ORDER_NUMBER, raw, ReasonCode.EMPTY, ORDER_NUMBER_HINT)
    match = ORDER_NUMBER_PATTERN.fullmatch(compact)
    if match is None:
        return _rejected(FieldName.ORDER_NUMBER, raw, ReasonCode.BAD_FORMAT, ORDER_NUMBER_HINT)
    return FieldResult(
        field=FieldName.ORDER_NUMBER, proposed=raw, accepted=True, value=f"NG-{match.group(1)}"
    )


def _rejected(field: FieldName, raw: str, reason: ReasonCode, hint: str) -> FieldResult:
    return FieldResult(field=field, proposed=raw, accepted=False, reason_code=reason, hint=hint)


def missing(draft: TicketDraft) -> list[FieldName]:
    """Required fields that have no accepted value yet."""
    return [field for field in REQUIRED_FIELDS if getattr(draft, field.value) is None]


def to_ticket(draft: TicketDraft, ticket_id: str) -> Ticket:
    still_missing = missing(draft)
    if still_missing or draft.order_number is None:
        raise IncompleteTicketError(f"missing fields: {', '.join(still_missing)}")
    return Ticket(ticket_id=ticket_id, order_number=draft.order_number)
