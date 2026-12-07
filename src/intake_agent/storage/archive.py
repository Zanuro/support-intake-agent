"""An allowlisted event record for long-term storage. No field accepts customer free text."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import (
    Category,
    FieldName,
    InvalidFieldValueError,
    ReasonCode,
    Urgency,
    normalise_category,
    normalise_urgency,
)
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.language import SUPPORTED, Language
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    ErrorStage,
    FieldEvent,
    Speaker,
)


class _ArchiveModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ArchivedTurn(_ArchiveModel):
    index: int
    role: Speaker
    language: Language | None
    spoken: bool


class ArchivedFieldEvent(_ArchiveModel):
    turn: int
    field: FieldName
    accepted: bool
    reason_code: ReasonCode | None
    category: Category | None = None
    urgency: Urgency | None = None

    @classmethod
    def from_event(cls, event: FieldEvent) -> "ArchivedFieldEvent":
        category = None
        urgency = None
        try:
            if event.accepted and event.field == FieldName.CATEGORY:
                category = Category(normalise_category(event.proposed))
            elif event.accepted and event.field == FieldName.URGENCY:
                urgency = Urgency(normalise_urgency(event.proposed))
        except InvalidFieldValueError:
            # Older records may contain proposals the current normalizer cannot classify.
            pass
        return cls(
            turn=event.turn,
            field=event.field,
            accepted=event.accepted,
            reason_code=event.reason_code,
            category=category,
            urgency=urgency,
        )


class EventRecord(_ArchiveModel):
    schema_version: Literal["events-1"] = "events-1"
    channel: ChannelKind
    status: ConversationStatus
    close_reason: CloseReason | None
    category: Category | None
    urgency: Urgency | None
    turns: list[ArchivedTurn]
    field_events: list[ArchivedFieldEvent]
    missing_fields: list[FieldName]
    error_stages: list[ErrorStage]
    summarised: bool
    linked: bool


def private_record(source: ConversationRecord) -> EventRecord:
    return EventRecord(
        channel=source.channel,
        status=source.status,
        close_reason=source.close_reason,
        category=source.draft.category,
        urgency=source.draft.urgency,
        turns=[
            ArchivedTurn(
                index=t.index,
                role=t.role,
                language=Language(t.language) if t.language in SUPPORTED else None,
                spoken=t.stt is not None,
            )
            for t in source.turns
        ],
        field_events=[ArchivedFieldEvent.from_event(e) for e in source.field_events],
        missing_fields=source.missing_fields,
        error_stages=[e.stage for e in source.errors],
        summarised=source.summary is not None,
        linked=bool(source.related_ticket_ids),
    )
