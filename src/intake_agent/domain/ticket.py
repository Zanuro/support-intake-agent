"""Ticket domain: the only code that accepts values into the ticket draft (ADR-A).

The LLM proposes values; `apply` normalises and validates them (rules per field live in
`domain.fields`) and returns the new draft plus a result per proposed field. Pure functions, no I/O.
"""

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import (
    FIELD_SPECS,
    Category,
    FieldName,
    FieldSpec,
    InvalidFieldValueError,
    ReasonCode,
    Urgency,
    validate,
)

REQUIRED_FIELDS: tuple[FieldName, ...] = tuple(spec.name for spec in FIELD_SPECS if spec.required)


class TicketDraft(BaseModel):
    """Values accepted so far. Only `apply` produces new drafts."""

    model_config = ConfigDict(frozen=True)

    order_number: str | None = None
    description: str | None = None
    category: Category | None = None
    urgency: Urgency | None = None
    customer_name: str | None = None
    contact_email: str | None = None


class Ticket(BaseModel):
    """A complete ticket: every required field holds an accepted value."""

    model_config = ConfigDict(frozen=True)

    ticket_id: str
    order_number: str
    description: str
    category: Category
    urgency: Urgency
    customer_name: str | None = None
    contact_email: str | None = None


class IncompleteTicketError(ValueError):
    """Raised when a ticket is built from a draft that still misses required fields."""


class ProposedValues(BaseModel):
    """Values the model proposes in one `update_ticket` call; untrusted until applied."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_number: str | None = None
    description: str | None = None
    category: str | None = None
    urgency: str | None = None
    customer_name: str | None = None
    contact_email: str | None = None


class FieldResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: FieldName
    proposed: str
    accepted: bool
    value: str | None = None
    reason_code: ReasonCode | None = None
    hint: str | None = None


def apply(
    draft: TicketDraft,
    proposed: ProposedValues,
    heard: str | None = None,
    answered: frozenset[FieldName] = frozenset(),
) -> tuple[TicketDraft, list[FieldResult]]:
    """Validate each proposed value; accepted ones replace the draft value, rejected ones don't.

    `heard` is everything the customer said; when given, fields with a `check_heard` rule (the
    order number) must appear in it. `answered`: fields the customer's latest message answers
    in their own words; the model's reading of it is trusted there (TASK-056).
    """
    results: list[FieldResult] = []
    for spec in FIELD_SPECS:
        raw = getattr(proposed, spec.name.value)
        if raw is None:
            continue
        result = _check(spec, raw, None if spec.name in answered else heard)
        if result.accepted:  # re-validated so enum fields hold enum members
            draft = TicketDraft.model_validate({**draft.model_dump(), spec.name: result.value})
        results.append(result)
    return draft, results


def _check(spec: FieldSpec, raw: str, heard: str | None) -> FieldResult:
    try:
        value = validate(spec, raw)
        if heard is not None and spec.check_heard is not None:
            spec.check_heard(value, heard)
    except InvalidFieldValueError as rejection:
        return FieldResult(
            field=spec.name,
            proposed=raw,
            accepted=False,
            reason_code=rejection.reason_code,
            hint=rejection.hint,
        )
    return FieldResult(field=spec.name, proposed=raw, accepted=True, value=value)


def missing(draft: TicketDraft) -> list[FieldName]:
    """Required fields that have no accepted value yet."""
    return [field for field in REQUIRED_FIELDS if getattr(draft, field.value) is None]


def to_ticket(draft: TicketDraft, ticket_id: str) -> Ticket:
    still_missing = missing(draft)
    if still_missing:
        raise IncompleteTicketError(f"missing fields: {', '.join(still_missing)}")
    return Ticket.model_validate({"ticket_id": ticket_id, **draft.model_dump()})
