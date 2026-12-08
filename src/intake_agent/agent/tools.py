"""Tools the model can call, and their pure handlers. Handlers route calls to the domain.

Each tool is a `Tool(spec, handle)` entry in `REGISTRY`; adding a tool is one handler and one entry.
A handler gets the validated call and the intake state and returns the new state plus the result
the model sees. Nothing here does I/O (the knowledge base searches an in-memory index).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from itertools import zip_longest
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from intake_agent.agent.problems import ProblemKind, TurnProblem
from intake_agent.domain.fields import FIELD_SPECS, FieldName, FieldSpec, ReasonCode, phrase_key
from intake_agent.domain.intake_state import (
    EndReason,
    EndRefusedError,
    IntakeState,
    Refusal,
    SubmitRefusedError,
)
from intake_agent.domain.language import Language, detect_language
from intake_agent.domain.ticket import FieldResult, ProposedValues
from intake_agent.knowledge import KnowledgeBase, KnowledgeSearchError, Passage
from intake_agent.llm import ToolCall, ToolSpec


def _field_schema(spec: FieldSpec) -> JsonValue:
    need = "Required" if spec.required else "Optional"
    schema: dict[str, JsonValue] = {"type": "string", "description": f"{need}. {spec.hint}"}
    if spec.allowed:  # category, urgency: the model maps the customer's words (TASK-052)
        schema["enum"] = [str(value) for value in spec.allowed]
    return schema


# Plain `type` + `description` (+ `enum`) per field: Ollama's tool model drops richer JSON-schema
# keywords (e.g. the `anyOf` pydantic emits for optional fields). `ProposedValues` still
# validates the call.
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


REVIEW_REASONS = ("asked_for_a_person", "frustrated_with_this_chat")
OFFER_HUMAN_REVIEW = ToolSpec(
    name="offer_human_review",
    description=(
        "Offer to pass the case to a person on the support team (the system asks the customer "
        "and waits for a yes). reason: asked_for_a_person (the customer asks for a human, agent, "
        "manager, supervisor or someone real, in any words), frustrated_with_this_chat (the "
        "customer is fed up with this conversation: repeating themselves, says you don't "
        "understand or that this chat is useless). Not for anger about a product or a delivery: "
        "keep collecting the ticket then."
    ),
    parameters={
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "enum": list(REVIEW_REASONS),
                "description": "Why a person should take over.",
            }
        },
        "required": ["reason"],
        "additionalProperties": False,
    },
)


SEARCH_KNOWLEDGE_BASE = ToolSpec(
    name="search_knowledge_base",
    description=(
        "Search the Nimbus Gear help articles (shipping and tracking, delivery delays, "
        "international shipping, returns, refunds, exchanges, wrong or damaged items, warranty, "
        "care, tent pole and zipper repairs, payments, account, order changes) for a general "
        "question the customer asked. Returns passages with their article title; answer only "
        "from them. Never changes the ticket."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The customer's question in a few words, e.g. 'how long do "
                "refunds take'.",
            }
        },
        "required": ["query"],
        "additionalProperties": False,
    },
)
KB_TOP_K = 3  # passages per search: enough for a short answer, small enough for the prompt
MAX_QUERY_CHARS = 300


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


class KnowledgeLookup(BaseModel):
    """One knowledge-base search, as the record stores it (with the turn added by the session)."""

    model_config = ConfigDict(frozen=True)

    query: str
    article_ids: list[str]  # articles of the passages returned, best first, no repeats
    top_score: float | None  # the best passage's score; None when nothing matched
    titles: list[str] = []  # the articles' titles, same order (the page's "Sources" note)


class ToolOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: IntakeState
    field_results: list[FieldResult] = []
    content: str
    problem: TurnProblem | None = None  # recorded in `errors[]`
    lookup: KnowledgeLookup | None = None  # a knowledge-base search that ran
    passages: list[Passage] = []  # evidence for this turn only
    review: str | None = None  # offer_human_review accepted: its reason (TASK-054)


class MalformedToolCallError(ValueError):
    """The call can't be used as given; the message tells the model how to fix it."""


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    handle: Callable[[ToolCall, IntakeState], ToolOutcome]


def run_tool(call: ToolCall, state: IntakeState, tools: Sequence[Tool] = ()) -> ToolOutcome:
    """Route a model's tool call to its handler in `tools` (default: the ticket tools); an
    unusable call becomes a tool error."""
    tools = tools or REGISTRY
    tool = next((t for t in tools if t.spec.name == call.name), None)
    try:
        if call.parse_error is not None:
            raise MalformedToolCallError(
                f"Your tool call could not be read: {call.parse_error}. Nothing was saved; call "
                "the tool again with a JSON object of string values."
            )
        if tool is None:
            available = ", ".join(t.spec.name for t in tools)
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
    Refusal.NO_CLEAR_YES: "If the customer asked a general question (shipping, returns, "
    "refunds, warranty...), call search_knowledge_base and answer it. Then ask whether the "
    "ticket as read back is correct: they must clearly say yes, or tell you what to change.",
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
    if arguments.reason is EndReason.OUT_OF_SCOPE and (
        state.last_off_topic_turn != state.customer_turns - 1
    ):
        marked = state.model_copy(update={"last_off_topic_turn": state.customer_turns})
        result = EndConversationResult(
            ended=False, message="Answer or redirect once and continue intake."
        )
        return ToolOutcome(state=marked, content=result.model_dump_json())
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


class OfferReviewArguments(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: Literal["asked_for_a_person", "frustrated_with_this_chat"]


class OfferReviewResult(BaseModel):
    offered: bool
    message: str


def _offer_human_review(call: ToolCall, state: IntakeState) -> ToolOutcome:
    arguments = _arguments(
        OfferReviewArguments,
        call,
        fix=f"Nothing changed; reason must be one of: {', '.join(REVIEW_REASONS)}.",
    )
    if state.review_declined:
        result = OfferReviewResult(
            offered=False,
            message="The customer already declined a person this conversation. Don't offer "
            "again; answer them and continue the ticket.",
        )
        return ToolOutcome(state=state, content=result.model_dump_json())
    result = OfferReviewResult(
        offered=True, message="The system offers a person now; don't write a reply."
    )
    return ToolOutcome(state=state, content=result.model_dump_json(), review=arguments.reason)


class SearchArguments(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)


class FoundPassage(BaseModel):
    score: float
    article_id: str
    title: str
    section: str
    text: str


class SearchResult(BaseModel):
    """What the model sees after `search_knowledge_base`."""

    found: bool
    passages: list[FoundPassage]
    instructions: str


ANSWER_FROM_PASSAGES = (
    "Answer the customer's question in one or two sentences using only these passages, and name "
    "the title of the article you used. If they don't answer the question, say you don't have "
    "that information. Promise nothing about this customer's order. End with your next question "
    "about the ticket."
)
NOTHING_FOUND = (
    "No article answers this. Say you don't have that information and the support team will "
    "follow up; don't guess. End with your next question about the ticket."
)
SEARCH_FAILED = (
    "The knowledge base can't be searched right now. Tell the customer you can't check that at "
    "the moment and the support team will follow up, then ask your next question about the "
    "ticket."
)


def _search_knowledge_base(
    knowledge: KnowledgeBase, call: ToolCall, state: IntakeState
) -> ToolOutcome:
    """Search the articles; the ticket state is returned unchanged."""
    arguments = _arguments(
        SearchArguments,
        call,
        fix=f"Nothing was searched; send one field, query: the question in a few words "
        f"(at most {MAX_QUERY_CHARS} characters).",
    )
    try:
        passages = _search_both(knowledge, arguments.query, state.utterance)
    except KnowledgeSearchError as exc:
        problem = TurnProblem(kind=ProblemKind.KNOWLEDGE_SEARCH_FAILED, message=str(exc))
        content = ToolError(error=SEARCH_FAILED).model_dump_json()
        return ToolOutcome(state=state, content=content, problem=problem)
    instructions = ANSWER_FROM_PASSAGES if passages else NOTHING_FOUND
    if not passages and detect_language(arguments.query) in (Language.ES, Language.PT):
        instructions = "Retry the search once with an English query. " + NOTHING_FOUND
    result = SearchResult(
        found=bool(passages),
        passages=[FoundPassage.model_validate(p, from_attributes=True) for p in passages],
        instructions=instructions,
    )
    return ToolOutcome(
        state=state,
        content=result.model_dump_json(),
        lookup=_lookup(arguments.query, passages),
        passages=passages,
    )


def _search_both(knowledge: KnowledgeBase, query: str, utterance: str) -> list[Passage]:
    """The model's query and the customer's own words, merged (TASK-064): the model rewrites
    the question before it searches, and a rewording can lose the point ("¿cuántos días tengo
    para devolver un producto?" searched as "how long do returns take" finds the refund article,
    not the return window). The model's best passage stays first; then the two lists alternate,
    without repeats, up to KB_TOP_K."""
    found = knowledge.search(query, KB_TOP_K)
    if not utterance.strip() or phrase_key(utterance) == phrase_key(query):
        return found
    theirs = knowledge.search(utterance, KB_TOP_K)
    merged: list[Passage] = []
    for passage in (p for pair in zip_longest(found, theirs) for p in pair if p is not None):
        if len(merged) == KB_TOP_K:
            break
        if all((p.article_id, p.section) != (passage.article_id, passage.section) for p in merged):
            merged.append(passage)
    return merged


def _lookup(query: str, passages: list[Passage]) -> KnowledgeLookup:
    titles = dict.fromkeys((p.article_id, p.title) for p in passages)
    return KnowledgeLookup(
        query=query,
        article_ids=[article_id for article_id, _ in titles],
        top_score=passages[0].score if passages else None,
        titles=[title for _, title in titles],
    )


def registry(knowledge: KnowledgeBase) -> tuple[Tool, ...]:
    """Every tool the model may call: the ticket tools and the search over `knowledge`."""
    return (*REGISTRY, Tool(SEARCH_KNOWLEDGE_BASE, partial(_search_knowledge_base, knowledge)))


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
    Tool(OFFER_HUMAN_REVIEW, _offer_human_review),
)
# What the model is offered every turn (the agent pairs the search with its knowledge base).
TOOLS: tuple[ToolSpec, ...] = (*(tool.spec for tool in REGISTRY), SEARCH_KNOWLEDGE_BASE)
TOOL_NAMES: tuple[str, ...] = tuple(tool.name for tool in TOOLS)
