"""Tools the model can call, and their pure handlers. Handlers route calls to the domain.

Each tool is a `Tool(spec, handle)` entry in `REGISTRY`; adding a tool is one handler and one entry.
A handler gets the validated call and the intake state and returns the new state plus the result
the model sees. Nothing here does I/O.
"""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from intake_agent.agent.problems import ProblemKind, TurnProblem
from intake_agent.domain.fields import FIELD_SPECS, FieldName, FieldSpec, ReasonCode
from intake_agent.domain.intake_state import (
    EndReason,
    EndRefusedError,
    IntakeState,
    Refusal,
    SubmitRefusedError,
)
from intake_agent.domain.ticket import FieldResult, ProposedValues
from intake_agent.llm import ToolCall, ToolSpec


def _field_schema(spec: FieldSpec) -> JsonValue:
    need = "Required" if spec.required else "Optional"
    return {"type": "string", "description": f"{need}. {spec.hint}"}


# Plain `type` + `description` per field: Ollama's tool model drops richer JSON-schema keywords
# (e.g. the `anyOf` pydantic emits for optional fields). `ProposedValues` still validates the call.
UPDATE_TICKET_PARAMETERS: dict[str, JsonValue] = {
    "type": "object",
    "properties": {spec.name.value: _field_schema(spec) for spec in FIELD_SPECS},
    "additionalProperties": False,
}

UPDATE_TICKET = ToolSpec(
    name="update_ticket",
    description=(
        "Propose ticket values the customer gave; pass several fields at once when they gave "
        "several. Only include fields the customer actually gave in their messages. Returns "
        "accepted values, rejected values with a reason and hint, and the required fields still "
        "missing."
    ),
    parameters=UPDATE_TICKET_PARAMETERS,
)


SUBMIT_TICKET = ToolSpec(
    name="submit_ticket",
    description=(
        "Submit the ticket. Call it only after the ticket was read back to the customer and "
        "the customer clearly said yes. Takes no arguments; to change a value call "
        "update_ticket instead. Refused with a reason if the ticket is not ready."
    ),
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
)


END_CONVERSATION = ToolSpec(
    name="end_conversation",
    description=(
        "End the conversation without submitting. reason: customer_left (the customer wants to "
        "stop or leave), cannot_provide (after being asked again, the customer says they can't "
        "or won't give a required value), out_of_scope (the request is not a support ticket)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "enum": [reason.value for reason in EndReason],
                "description": "Why the conversation ends.",
            }
        },
        "required": ["reason"],
        "additionalProperties": False,
    },
)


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
    model_config = ConfigDict(extra="forbid")

    state: IntakeState
    field_results: list[FieldResult] = []
    content: str
    problem: TurnProblem | None = None  # recorded in `errors[]`


class MalformedToolCallError(ValueError):
    """The call can't be used as given; the message tells the model how to fix it."""


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    handle: Callable[[ToolCall, IntakeState], ToolOutcome]


def run_tool(call: ToolCall, state: IntakeState) -> ToolOutcome:
    """Route a model's tool call to its handler; an unusable call becomes a tool error."""
    tool = _TOOLS_BY_NAME.get(call.name)
    try:
        if call.parse_error is not None:
            raise MalformedToolCallError(
                f"Your tool call could not be read: {call.parse_error}. Nothing was saved; call "
                "the tool again with a JSON object of string values."
            )
        if tool is None:
            available = ", ".join(TOOL_NAMES)
            raise MalformedToolCallError(
                f"Unknown tool {call.name!r}. Available tools: {available}."
            )
        return tool.handle(call, state)
    except MalformedToolCallError as exc:
        problem = TurnProblem(kind=ProblemKind.MALFORMED_TOOL_CALL, message=str(exc))
        return ToolOutcome(
            state=state, content=ToolError(error=str(exc)).model_dump_json(), problem=problem
        )


def _update_ticket(call: ToolCall, state: IntakeState) -> ToolOutcome:
    proposed = _arguments(
        ProposedValues,
        call,
        fix=f"Nothing was saved; send text values for these fields only: {', '.join(FieldName)}.",
    )
    if not proposed.model_dump(exclude_none=True):
        raise MalformedToolCallError("update_ticket needs at least one field with a value.")
    new_state, results = state.update(proposed)
    content = _describe(results, new_state).model_dump_json()
    return ToolOutcome(state=new_state, field_results=results, content=content)


class SubmitTicketResult(BaseModel):
    submitted: bool
    reason_code: Refusal | None = None
    message: str | None = None
    next_step: str | None = None


# What the model should do instead, per refusal (the brief repeats it next turn).
NEXT_STEP: dict[Refusal, str] = {
    Refusal.FIELDS_MISSING: "Ask the customer for the missing fields first.",
    Refusal.NOT_READ_BACK: "The system reads the ticket back to the customer first; reply "
    "briefly and do not say the ticket is submitted.",
    Refusal.CHANGED_SINCE_READ_BACK: "The system reads the changed ticket back to the customer "
    "first; do not say the ticket is submitted.",
    Refusal.NO_CLEAR_YES: "Ask the customer whether the ticket as read back is correct: they "
    "must clearly say yes, or tell you what to change.",
    Refusal.NOTHING_MISSING: "Every required field is valid: ask the customer to confirm the "
    "ticket instead.",
    Refusal.ALREADY_CLOSED: "The conversation is closed; say goodbye.",
}


def _submit_ticket(call: ToolCall, state: IntakeState) -> ToolOutcome:
    if call.arguments:
        raise MalformedToolCallError(
            f"submit_ticket takes no arguments (got {', '.join(call.arguments)}). Nothing was "
            "submitted; to change a value call update_ticket, then the ticket is read back again."
        )
    try:
        closed = state.submit()
    except SubmitRefusedError as refused:
        result = SubmitTicketResult(
            submitted=False,
            reason_code=refused.reason_code,
            message=refused.message,
            next_step=NEXT_STEP[refused.reason_code],
        )
        problem = TurnProblem(kind=ProblemKind.SUBMIT_REFUSED, message=str(refused))
        return ToolOutcome(state=state, content=result.model_dump_json(), problem=problem)
    return ToolOutcome(state=closed, content=SubmitTicketResult(submitted=True).model_dump_json())


class EndConversationArguments(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: EndReason


class EndConversationResult(BaseModel):
    ended: bool
    reason_code: Refusal | None = None
    message: str | None = None
    next_step: str | None = None


def _end_conversation(call: ToolCall, state: IntakeState) -> ToolOutcome:
    arguments = _arguments(
        EndConversationArguments,
        call,
        fix=f"Nothing changed; reason must be one of: {', '.join(EndReason)}.",
    )
    try:
        closed = state.end(arguments.reason)
    except EndRefusedError as refused:
        result = EndConversationResult(
            ended=False,
            reason_code=refused.reason_code,
            message=refused.message,
            next_step=NEXT_STEP[refused.reason_code],
        )
        problem = TurnProblem(kind=ProblemKind.END_REFUSED, message=str(refused))
        return ToolOutcome(state=state, content=result.model_dump_json(), problem=problem)
    return ToolOutcome(state=closed, content=EndConversationResult(ended=True).model_dump_json())


def _describe(results: list[FieldResult], state: IntakeState) -> UpdateTicketResult:
    return UpdateTicketResult(
        accepted={r.field: r.value for r in results if r.accepted and r.value is not None},
        rejected=[
            Rejection(field=r.field, value=r.proposed, reason_code=r.reason_code, hint=r.hint)
            for r in results
            if not r.accepted and r.reason_code is not None and r.hint is not None
        ],
        missing=state.missing,
    )


def _arguments[M: BaseModel](model: type[M], call: ToolCall, *, fix: str) -> M:
    """The call's arguments as the tool's typed model, or a tool error saying how to fix them."""
    try:
        return model.model_validate(call.arguments)
    except ValidationError as exc:
        raise MalformedToolCallError(
            f"Invalid {call.name} arguments: {_summarise(exc)}. {fix}"
        ) from exc


def _summarise(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
    )


REGISTRY: tuple[Tool, ...] = (
    Tool(UPDATE_TICKET, _update_ticket),
    Tool(SUBMIT_TICKET, _submit_ticket),
    Tool(END_CONVERSATION, _end_conversation),
)
TOOLS: tuple[ToolSpec, ...] = tuple(tool.spec for tool in REGISTRY)
TOOL_NAMES: tuple[str, ...] = tuple(tool.name for tool in TOOLS)
_TOOLS_BY_NAME: dict[str, Tool] = {tool.spec.name: tool for tool in REGISTRY}
