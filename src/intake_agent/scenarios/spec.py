"""Scenario specs (data) and the pure check of a stored record against a scenario's outcome.

A spec names only outcomes code guarantees: status, close reason, validated field values, missing
fields, values that must not have been invented. Never reply wording (real-model prose varies).
"""

import contextlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from intake_agent.agent.messages import Line, line
from intake_agent.domain.fields import (
    SPECS_BY_NAME,
    FieldName,
    InvalidFieldValueError,
    validate,
)
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.language import Language, detect_language
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.domain.ticket import TicketDraft


class Expected(BaseModel):
    """The outcome a scenario must leave in the stored record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: ConversationStatus
    close_reasons: list[CloseReason] = Field(min_length=1)  # any one of these
    fields: dict[FieldName, str] = {}  # exact validated values in the stored draft
    present: list[FieldName] = []  # must hold some value (free text such as the description)
    absent: list[FieldName] = []  # must be empty: the customer never gave it (no invented value)
    missing: list[FieldName] | None = None  # exact `missing_fields`, when given
    rejected: list[FieldName] = []  # at least one proposed value refused by the domain
    # Values accepted before the final one: the correction really replaced an accepted value.
    corrected: dict[FieldName, str] = {}
    max_customer_turns: int | None = None
    # The conversation language at the end (PRD 003); every reply written in it must not read
    # as another language (judged by the same deterministic detector, not by wording).
    language: Language | None = None
    # Knowledge-base articles some search must have returned (PRD 004). Whether the model searches
    # is model behaviour, like calling update_ticket; what the search returned is stored by code.
    looked_up: list[str] = []
    # Memory across sessions (PRD 005): an earlier contact was recalled and its ticket named to
    # the customer (False: nothing recalled); the record was linked to it (False: no link).
    recalled: bool | None = None
    linked: bool | None = None
    # TASK-024 safer recall (measured in TASK-030): the earlier issue line was said to the customer
    # (True: the email matched), or never said (False: order number only or another email).
    issue_said: bool | None = None
    review_offer_turns: list[int] | None = None  # one-based customer turns; [] means no offer
    # Text no agent turn may contain (case-insensitive), e.g. the unknown-policy line in answer to a
    # question about the ticket itself, or Markdown the page shows as raw asterisks (TASK-050).
    agent_never_says: list[str] = []


class EarlierConversation(BaseModel):
    """A conversation held before the scenario's own, with the same memory (PRD 005)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    customer: list[str] = Field(min_length=1)
    expected: Expected


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    about: str
    customer: list[str] = Field(min_length=1)  # what the customer types, one line per turn
    spoken: list[str] | None = None  # voice-capable: what the customer says, one clip per turn
    expected: Expected
    # Held first, as text, sharing one memory store with this scenario's conversation (PRD 005).
    earlier: list[EarlierConversation] = []

    @model_validator(mode="after")
    def _spoken_turn_for_turn(self) -> "Scenario":
        if self.spoken is not None and len(self.spoken) != len(self.customer):
            raise ValueError(
                f"{len(self.customer)} typed lines but {len(self.spoken)} spoken: say each turn"
            )
        return self


class ScenarioFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scenarios: list[Scenario] = Field(min_length=1)

    @field_validator("scenarios")
    @classmethod
    def _unique_names(cls, scenarios: list[Scenario]) -> list[Scenario]:
        names = [s.name for s in scenarios]
        if duplicates := sorted({n for n in names if names.count(n) > 1}):
            raise ValueError(f"duplicate scenario name: {', '.join(duplicates)}")
        return scenarios


class ScenarioSpecError(ValueError):
    """The scenario file can't be used; the message names the file, the place and the problem."""


def load_scenarios(path: Path) -> list[Scenario]:
    """The scenarios in a JSON spec file. Raises ScenarioSpecError."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScenarioSpecError(f"Cannot read the scenario file {path}: {exc}") from exc
    try:
        return ScenarioFile.model_validate_json(text).scenarios
    except ValidationError as exc:
        raise ScenarioSpecError(f"Bad scenario file {path}: {_describe(exc)}") from exc


def _describe(exc: ValidationError) -> str:
    """`scenarios.0.expected.status: Input should be 'in_progress', 'complete', …` per problem."""
    return "; ".join(
        f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
    )


def mismatches(record: ConversationRecord, expected: Expected) -> list[str]:
    """How the stored record differs from the expected outcome; empty when it matches."""
    return [
        *_close_mismatches(record, expected),
        *_field_mismatches(record.draft, expected),
        *_flow_mismatches(record, expected),
        *_language_mismatches(record, expected.language),
        *_memory_mismatches(record, expected),
        *_review_mismatches(record, expected),
        *_said_mismatches(record, expected.agent_never_says),
    ]


def _said_mismatches(record: ConversationRecord, forbidden: list[str]) -> list[str]:
    return [
        f"agent turn {turn.index} says {phrase!r}: {turn.text}"
        for turn in record.turns
        if turn.role is Speaker.AGENT
        for phrase in forbidden
        if phrase.casefold() in turn.text.casefold()
    ]


def _review_mismatches(record: ConversationRecord, expected: Expected) -> list[str]:
    if expected.review_offer_turns is None:
        return []
    offers = {line(Line.REVIEW_OFFER, language) for language in Language}
    customer_turn = 0
    observed = []
    for turn in record.turns:
        if turn.role is Speaker.CUSTOMER:
            customer_turn += 1
        elif turn.text in offers:
            observed.append(customer_turn)
    if observed == expected.review_offer_turns:
        return []
    return [f"review offers on turns {observed}, expected {expected.review_offer_turns}"]


def _memory_mismatches(record: ConversationRecord, expected: Expected) -> list[str]:
    """Whether memory recalled an earlier contact, said it, and linked the record to it."""
    found: list[str] = []
    contacts = record.recall.contacts if record.recall is not None else []
    if expected.recalled is True and not contacts:
        found.append("recall: nothing was recalled, expected an earlier contact")
    if expected.recalled is False and contacts:
        found.append(f"recall: recalled {contacts[0].conversation_id}, expected nothing")
    if expected.recalled and contacts and contacts[0].ticket_id is not None:
        said = [t.text for t in record.turns if t.role is Speaker.AGENT]
        if not any(contacts[0].ticket_id in text for text in said):
            found.append(f"recall: no agent turn names ticket {contacts[0].ticket_id}")
    said_issue = issue_said(record)
    if expected.issue_said is True and not said_issue:
        found.append("recall: the earlier issue was never said, expected it (email matched)")
    if expected.issue_said is False and said_issue:
        found.append(
            "recall: the earlier issue was said, expected it kept back (no matching email)"
        )
    linked = record.related_ticket_ids or record.previous_conversation_ids
    if expected.linked is True and not linked:
        found.append("linked: no related ticket, expected the earlier one")
    if expected.linked is False and linked:
        shown = ", ".join(record.related_ticket_ids or record.previous_conversation_ids)
        found.append(f"linked: linked to {shown}, expected no link")
    return found


def issue_said(record: ConversationRecord) -> bool:
    """Some agent turn says a recalled contact's issue line (verbatim, as code's line quotes it)."""
    contacts = record.recall.contacts if record.recall is not None else []
    issues = [c.issue for c in contacts if c.issue]
    said = [t.text for t in record.turns if t.role is Speaker.AGENT]
    return any(issue in text for issue in issues for text in said)


def _language_mismatches(record: ConversationRecord, language: Language | None) -> list[str]:
    if language is None:
        return []
    if record.language != language:
        return [f"language: {record.language!r}, expected {language.value!r}"]
    found = []
    for turn in record.turns:
        if turn.role is not Speaker.AGENT or turn.language != language:
            continue
        written_in = detect_language(turn.text)
        if written_in is not None and written_in != language:
            found.append(
                f"agent turn {turn.index} is written in {written_in}, expected {language}: "
                f"{turn.text!r}"
            )
    return found


def _close_mismatches(record: ConversationRecord, expected: Expected) -> list[str]:
    found: list[str] = []
    if record.status != expected.status:
        found.append(f"status: {record.status}, expected {expected.status}")
    if record.close_reason not in expected.close_reasons:
        allowed = ", ".join(expected.close_reasons)
        found.append(f"close_reason: {record.close_reason}, expected one of {allowed}")
    return found


def _flow_mismatches(record: ConversationRecord, expected: Expected) -> list[str]:
    """What is still missing, which proposals code refused, how many turns it took."""
    found: list[str] = []
    if expected.missing is not None and record.missing_fields != expected.missing:
        stored = [str(name) for name in record.missing_fields]
        found.append(f"missing_fields: {stored}, expected {[str(n) for n in expected.missing]}")
    refused = {event.field for event in record.field_events if not event.accepted}
    found += [
        f"{name}: no proposed value was rejected, expected one"
        for name in expected.rejected
        if name not in refused
    ]
    found += [
        f"{name}: {earlier!r} was never accepted before the correction"
        for name, earlier in expected.corrected.items()
        if earlier not in accepted_values(record, name)
    ]
    returned = [a for lookup in record.kb_lookups for a in lookup.article_ids]
    shown = ", ".join(dict.fromkeys(returned)) or "nothing"
    found += [
        f"kb_lookups: no search returned {article!r} (found: {shown})"
        for article in expected.looked_up
        if article not in returned
    ]
    turns = customer_turns(record)
    if expected.max_customer_turns is not None and turns > expected.max_customer_turns:
        found.append(f"customer turns: {turns}, expected at most {expected.max_customer_turns}")
    return found


def accepted_values(record: ConversationRecord, name: FieldName) -> set[str]:
    """The field's values the domain accepted during the conversation (normalised again: the
    stored event keeps what the model proposed)."""
    spec = SPECS_BY_NAME[name]
    accepted = set()
    for event in record.field_events:
        if event.field == name and event.accepted:
            with contextlib.suppress(InvalidFieldValueError):
                accepted.add(validate(spec, event.proposed))
    return accepted


def customer_turns(record: ConversationRecord) -> int:
    return sum(1 for turn in record.turns if turn.role is Speaker.CUSTOMER)


def mean_reply_ms(record: ConversationRecord) -> int | None:
    """Mean time from a customer turn to the agent's reply (TTS playback excluded)."""
    latencies = [t.latency_ms for t in record.turns if t.latency_ms is not None]
    return round(sum(latencies) / len(latencies)) if latencies else None


def _field_mismatches(draft: TicketDraft, expected: Expected) -> list[str]:
    values = draft.model_dump(mode="json")
    found = [
        f"{name}: {_shown(values[name])}, expected {want!r}"
        for name, want in expected.fields.items()
        if values[name] != want
    ]
    found += [f"{name}: empty, expected a value" for name in expected.present if not values[name]]
    found += [
        f"{name}: {values[name]!r}, expected empty (never given)"
        for name in expected.absent
        if values[name] is not None
    ]
    return found


def _shown(value: str | None) -> str:
    return "empty" if value is None else repr(value)
