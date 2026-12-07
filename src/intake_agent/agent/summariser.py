"""Summariser: the end-of-conversation summary for the support team (PRD § Modules)."""

import asyncio
import json
import re
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from intake_agent.agent.prompts import SUMMARY_PROMPT
from intake_agent.domain.fields import FIELD_SPECS, SPECS_BY_NAME, FieldName
from intake_agent.domain.intake_state import CloseReason
from intake_agent.domain.language import LANGUAGE_NAMES, Language, detect_language, supported
from intake_agent.domain.record import ConversationRecord, Speaker, Summary, SummarySource
from intake_agent.llm import (
    ChatMessage,
    ChatModelError,
    ChatModelTimeoutError,
    Fallback,
    ModelResponse,
    Role,
    StructuredChatModel,
)

MAX_KEY_POINTS = 6
_Sentences = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
_Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class ModelSummary(BaseModel):
    """What the summary model must return (its JSON schema is sent as Ollama's `format`)."""

    model_config = ConfigDict(extra="forbid")

    summary: _Sentences
    key_points: Annotated[list[_Line], Field(min_length=1, max_length=MAX_KEY_POINTS)]
    customer_goal: _Line
    next_action: _Line


SUMMARY_SCHEMA = ModelSummary.model_json_schema()


class SummaryProblemKind(StrEnum):
    """Why the model summary wasn't used; stored as the `kind` of an `errors[]` entry."""

    UNAVAILABLE = "summary_unavailable"
    TIMEOUT = "summary_timeout"
    INVALID_JSON = "summary_invalid_json"
    INVALID = "summary_invalid"
    UNGROUNDED = "summary_ungrounded"
    CONFLICTING_URGENCY = "summary_conflicting_urgency"
    EMPTY_TRANSCRIPT = "summary_empty_transcript"
    NOT_ENGLISH = "summary_not_english"
    INTERRUPTED = "summary_interrupted"  # Ctrl-C while the summary model was answering


class SummaryProblem(BaseModel):
    kind: SummaryProblemKind
    message: str


class SummaryOutcome(BaseModel):
    summary: Summary
    problem: SummaryProblem | None = None
    fallback: Fallback | None = None  # a fallback model wrote the summary (TASK-022)


class SummaryError(Exception):
    """The summary model gave no usable summary; the record gets the fallback summary instead."""

    kind: SummaryProblemKind


class SummaryUnavailableError(SummaryError):
    """The summary model can't be reached or answered with an error."""

    kind = SummaryProblemKind.UNAVAILABLE


class SummaryTimeoutError(SummaryError):
    """No summary within the summary timeout (kept short so closing stays snappy)."""

    kind = SummaryProblemKind.TIMEOUT


class InvalidSummaryJsonError(SummaryError):
    """The answer is not JSON at all (e.g. cut off)."""

    kind = SummaryProblemKind.INVALID_JSON


class InvalidSummaryError(SummaryError):
    """The answer is JSON but doesn't match the summary schema."""

    kind = SummaryProblemKind.INVALID


class EmptyTranscriptError(SummaryError):
    """The customer never said anything: there is nothing for the model to summarise."""

    kind = SummaryProblemKind.EMPTY_TRANSCRIPT


class UngroundedSummaryError(SummaryError):
    """The summary names an order number or ticket id that the conversation never mentions."""

    kind = SummaryProblemKind.UNGROUNDED


class ConflictingUrgencyError(SummaryError):
    kind = SummaryProblemKind.CONFLICTING_URGENCY


class NonEnglishSummaryError(SummaryError):
    kind = SummaryProblemKind.NOT_ENGLISH


class Summariser:
    def __init__(self, model: StructuredChatModel, timeout_s: float) -> None:
        self._model = model
        self._timeout_s = timeout_s

    @property
    def model_id(self) -> str:
        return self._model.model_id

    async def summarise(self, record: ConversationRecord) -> SummaryOutcome:
        """The model's summary, or the fallback summary plus the problem. Never raises."""
        try:
            return await self._from_model(record)
        except SummaryError as exc:
            problem = SummaryProblem(kind=exc.kind, message=str(exc))
            return SummaryOutcome(summary=fallback_summary(record), problem=problem)

    async def _from_model(self, record: ConversationRecord) -> SummaryOutcome:
        if not any(turn.role is Speaker.CUSTOMER for turn in record.turns):
            raise EmptyTranscriptError("the customer said nothing; summary built from the record")
        conversation = render_conversation(record)
        answer = await self._ask(conversation)
        parsed = _parse(answer.text)
        if detect_language(parsed.summary) in (Language.ES, Language.PT):
            answer = await self._ask(conversation, retry_english=True)
            parsed = _parse(answer.text)
            if detect_language(parsed.summary) in (Language.ES, Language.PT):
                raise NonEnglishSummaryError("summary stayed in the customer language after retry")
        _check_grounded(parsed, conversation)
        summary = Summary(
            summary=_plain_words(parsed.summary),
            key_points=[_plain_words(point) for point in parsed.key_points],
            customer_goal=_plain_words(parsed.customer_goal),
            next_action=_plain_words(parsed.next_action),
            generated_by=SummarySource.LLM,
        )
        # Keep the accepted handoff facts even when fluent model prose leaves them out.
        facts = " ".join(
            [summary.summary, *summary.key_points, summary.customer_goal, summary.next_action]
        )
        additions = []
        draft = record.ticket or record.draft
        if record.ticket and record.ticket.ticket_id.upper() not in {
            match.upper() for match in _IDENTIFIERS.findall(facts)
        }:
            additions.append(f"Ticket {record.ticket.ticket_id}.")
        if draft.customer_name and draft.customer_name.casefold() not in facts.casefold():
            additions.append(f"Customer: {draft.customer_name}.")
        levels = {
            left or right
            for left, right in re.findall(
                r"\b(low|medium|high|critical)[- ](?:urgency|priority)\b"
                r"|\b(?:urgency|priority)[: ]+(?:is )?(low|medium|high|critical)\b",
                facts.casefold(),
            )
        }
        if any(level != draft.urgency for level in levels):
            raise ConflictingUrgencyError("summary urgency conflicts with the accepted ticket data")
        if draft.urgency and not levels:
            additions.append(f"Urgency: {draft.urgency.value}.")
        if additions:
            summary = summary.model_copy(
                update={"summary": " ".join([summary.summary, *additions])}
            )
        return SummaryOutcome(summary=summary, fallback=answer.fallback)

    async def _ask(self, conversation: str, *, retry_english: bool = False) -> ModelResponse:
        """One schema-constrained model call within the summary timeout."""
        instruction = SUMMARY_PROMPT + (" Write every field in English." if retry_english else "")
        messages = [
            ChatMessage(role=Role.SYSTEM, content=instruction),
            ChatMessage(role=Role.USER, content=conversation),  # customer text stays user data
        ]
        try:
            async with asyncio.timeout(self._timeout_s):
                return await self._model.complete_json(messages, SUMMARY_SCHEMA)
        except TimeoutError as exc:
            raise SummaryTimeoutError(f"no summary within {self._timeout_s:g} s") from exc
        except ChatModelTimeoutError as exc:
            raise SummaryTimeoutError(str(exc)) from exc
        except ChatModelError as exc:
            raise SummaryUnavailableError(f"{exc.kind}: {exc}") from exc


def _parse(raw: str) -> ModelSummary:
    """Untrusted model output → a validated `ModelSummary`."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidSummaryJsonError(f"the summary is not JSON: {exc}") from exc
    try:
        return ModelSummary.model_validate(data)
    except ValidationError as exc:
        raise InvalidSummaryError(f"the summary does not match its schema: {exc}") from exc


# Identifiers a summary could invent; each one it names must appear in the conversation.
_IDENTIFIERS = re.compile(r"\b(?:NG-\d{6}|TKT-[0-9A-Z]+)\b", re.IGNORECASE)


def _check_grounded(summary: ModelSummary, conversation: str) -> None:
    known = {match.upper() for match in _IDENTIFIERS.findall(conversation)}
    invented = {match.upper() for match in _IDENTIFIERS.findall(summary.model_dump_json())} - known
    if invented:
        raise UngroundedSummaryError(
            f"the summary names {', '.join(sorted(invented))}, which the conversation never does"
        )


# Field names and enum values the model may copy from the ticket details ("damaged_item").
_SNAKE_CASE_TERMS = {
    term for spec in FIELD_SPECS for term in (spec.name.value, *spec.value_labels) if "_" in term
}
_SNAKE_CASE = re.compile(r"\b(" + "|".join(map(re.escape, sorted(_SNAKE_CASE_TERMS))) + r")\b")


def _plain_words(text: str) -> str:
    """'damaged_item' → 'damaged item'; anything else (emails too) is left as written."""
    return _SNAKE_CASE.sub(lambda match: match.group(1).replace("_", " "), text)


_SPEAKERS = {Speaker.CUSTOMER: "Customer", Speaker.AGENT: "Agent"}


def render_conversation(record: ConversationRecord) -> str:
    """The closed conversation as the summary model reads it, values in plain words."""
    ticket = record.ticket
    lines = [
        f"Outcome: {record.status} ({_closed_because(record)})",
        f"Ticket {ticket.ticket_id} submitted." if ticket else "No ticket was submitted.",
        f"Customer language: {_language_name(record.language)}",
        "Ticket details accepted:",
        *(f"- {line}" for line in _fact_lines(record) or ["none"]),
        "Transcript:",
        *(f"{_SPEAKERS[turn.role]}: {turn.text}" for turn in record.turns),
    ]
    return "\n".join(lines)


def _language_name(code: str) -> str:
    known = supported(code)
    return code if known is None else LANGUAGE_NAMES[known]


# Why the conversation closed, for the support team (the customer hears replies.closing_line).
_CLOSED_BECAUSE: dict[CloseReason, str] = {
    CloseReason.HUMAN_REVIEW: "the customer requested human review",
    CloseReason.CONFIRMED: "the customer confirmed the ticket",
    CloseReason.REASK_CAP: "a required detail was still missing after repeated attempts",
    CloseReason.TURN_CAP: "the conversation reached the turn limit",
    CloseReason.LLM_CALL_CAP: "repeated technical trouble with the language model",
    CloseReason.CUSTOMER_LEFT: "the customer said goodbye",
    CloseReason.CANNOT_PROVIDE: "the customer could not provide a required detail",
    CloseReason.OUT_OF_SCOPE: "the request was not something to file as a support ticket",
    CloseReason.INPUT_ENDED: "the customer closed the chat",
    CloseReason.MODEL_FAILURE: "the language model could not be reached on several turns in a row",
}


def _closed_because(record: ConversationRecord) -> str:
    if record.close_reason is None:
        return "the conversation ended unexpectedly"
    return _CLOSED_BECAUSE[record.close_reason]


def interrupted_summary(record: ConversationRecord) -> SummaryOutcome:
    """The outcome when the summary call was cancelled (Ctrl-C): the fallback, saying why."""
    problem = SummaryProblem(
        kind=SummaryProblemKind.INTERRUPTED,
        message="interrupted (Ctrl-C) before the summary model answered",
    )
    return SummaryOutcome(summary=fallback_summary(record), problem=problem)


def fallback_summary(record: ConversationRecord) -> Summary:
    """A summary built by code from the record alone (pure): used when the model fails."""
    description = record.draft.description
    goal = (
        f'Get help with: "{description}"'
        if description
        else "Not stated: the customer did not describe the problem."
    )
    ticket = record.ticket
    if ticket is not None:
        summary = f"Ticket {ticket.ticket_id} was submitted for order {ticket.order_number}."
        next_action = f"Follow up on ticket {ticket.ticket_id}."
    else:
        summary = f"The ticket was not submitted: {_closed_because(record)}."
        next_action = _next_action_without_ticket(record)
    return Summary(
        summary=summary,
        key_points=_fact_lines(record),
        customer_goal=goal,
        next_action=next_action,
        generated_by=SummarySource.FALLBACK,
    )


def _next_action_without_ticket(record: ConversationRecord) -> str:
    missing = _missing_labels(record)
    to_do = (
        f"get the missing details: {missing}"
        if missing
        else "confirm the details they gave and submit the ticket"
    )
    contact = record.draft.contact_email
    if contact is None:
        return (
            "No contact details were given: wait for the customer to get in touch again, "
            f"then {to_do}."
        )
    return f"Contact the customer at {contact} to {to_do}."


# How each fact is named in a summary when the customer-facing label reads oddly there.
_FACT_NAMES = {FieldName.DESCRIPTION: "What happened"}


def _fact_lines(record: ConversationRecord) -> list[str]:
    """Each accepted value in plain words, then what is still missing."""
    lines = [
        f"{_FACT_NAMES.get(spec.name, spec.label.capitalize())}: "
        f"{_plain_value(spec.name, str(value))}"
        for spec in FIELD_SPECS
        if (value := getattr(record.draft, spec.name.value)) is not None
    ]
    if record.missing_fields:
        lines.append(f"Still missing: {_missing_labels(record)}")
    return lines


def _missing_labels(record: ConversationRecord) -> str:
    return ", ".join(SPECS_BY_NAME[field].label for field in record.missing_fields)


def _plain_value(field: FieldName, value: str) -> str:
    if field is FieldName.DESCRIPTION:
        return f'"{value}"'
    return value.replace("_", " ") if SPECS_BY_NAME[field].value_labels else value
