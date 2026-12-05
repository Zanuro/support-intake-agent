"""The stored conversation record (schema v1): the JSON contract written to disk (ADR-E).

The v1 field set is filled in by the PRD 001 slices as they land; once PRD 001 ships, changing a
field name or meaning requires bumping SCHEMA_VERSION.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from intake_agent.domain.fields import FieldName, ReasonCode
from intake_agent.domain.ticket import Ticket, TicketDraft

SCHEMA_VERSION = "1"


class ChannelKind(StrEnum):
    TEXT = "text"
    VOICE = "voice"


class ConversationStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    ABANDONED = "abandoned"
    FAILED = "failed"


class Speaker(StrEnum):
    CUSTOMER = "customer"
    AGENT = "agent"


class Turn(BaseModel):
    index: int
    role: Speaker
    text: str
    at: datetime
    latency_ms: int | None = None


class FieldEvent(BaseModel):
    turn: int
    field: FieldName
    proposed: str
    accepted: bool
    reason_code: ReasonCode | None = None


class ErrorStage(StrEnum):
    LLM = "llm"
    STT = "stt"
    TTS = "tts"
    AUDIO = "audio"
    STORAGE = "storage"


class ErrorEntry(BaseModel):
    at: datetime
    stage: ErrorStage
    kind: str
    message: str


class Metadata(BaseModel):
    app_version: str
    prompt_version: str
    models: dict[str, str]
    caps: dict[str, int]


class ConversationRecord(BaseModel):
    schema_version: Literal["1"] = SCHEMA_VERSION
    conversation_id: str
    channel: ChannelKind
    status: ConversationStatus = ConversationStatus.IN_PROGRESS
    started_at: datetime
    ended_at: datetime | None = None
    language: str = "en"
    ticket: Ticket | None = None
    draft: TicketDraft = TicketDraft()
    missing_fields: list[FieldName] = []
    field_events: list[FieldEvent] = []
    turns: list[Turn] = []
    errors: list[ErrorEntry] = []
    metadata: Metadata
