"""Tools the model can call, and their pure handlers. Handlers route values to the domain."""

from pydantic import BaseModel, ValidationError

from intake_agent.domain.ticket import (
    FieldName,
    FieldResult,
    ProposedValues,
    ReasonCode,
    TicketDraft,
    apply,
    missing,
)
from intake_agent.llm import ToolCall, ToolSpec

UPDATE_TICKET = ToolSpec(
    name="update_ticket",
    description="Propose ticket values the customer gave. Returns accepted and rejected values.",
    parameters=ProposedValues.model_json_schema(),
)

TOOLS: tuple[ToolSpec, ...] = (UPDATE_TICKET,)


class Rejection(BaseModel):
    field: FieldName
    value: str
    reason_code: ReasonCode
    hint: str


class UpdateTicketResult(BaseModel):
    """What the model sees after `update_ticket`: the base for its next reply."""

    accepted: dict[FieldName, str]
    rejected: list[Rejection]
    missing: list[FieldName]


class ToolError(BaseModel):
    """Returned to the model when its tool call can't be used; nothing is stored."""

    error: str


class ToolOutcome(BaseModel):
    draft: TicketDraft
    field_results: list[FieldResult]
    content: str
    error: str | None = None


def run_tool(call: ToolCall, draft: TicketDraft) -> ToolOutcome:
    """Validate the call against the tool schema, then let the domain apply the values."""
    if call.name != UPDATE_TICKET.name:
        available = ", ".join(tool.name for tool in TOOLS)
        return _tool_error(draft, f"Unknown tool {call.name!r}. Available tools: {available}.")
    try:
        proposed = ProposedValues.model_validate(call.arguments)
    except ValidationError as exc:
        return _tool_error(draft, f"Invalid update_ticket arguments: {_summarise(exc)}")
    new_draft, results = apply(draft, proposed)
    content = _describe(results, new_draft).model_dump_json()
    return ToolOutcome(draft=new_draft, field_results=results, content=content)


def _describe(results: list[FieldResult], draft: TicketDraft) -> UpdateTicketResult:
    return UpdateTicketResult(
        accepted={r.field: r.value for r in results if r.accepted and r.value is not None},
        rejected=[
            Rejection(field=r.field, value=r.proposed, reason_code=r.reason_code, hint=r.hint)
            for r in results
            if not r.accepted and r.reason_code is not None and r.hint is not None
        ],
        missing=missing(draft),
    )


def _tool_error(draft: TicketDraft, message: str) -> ToolOutcome:
    content = ToolError(error=message).model_dump_json()
    return ToolOutcome(draft=draft, field_results=[], content=content, error=message)


def _summarise(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
    )
