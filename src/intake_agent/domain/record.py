"""The stored conversation record (schema v1): the JSON contract written to disk (ADR-E).

The v1 field set is filled in by the PRD 001 slices as they land; once PRD 001 ships, changing a
field name or meaning requires bumping SCHEMA_VERSION.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from intake_agent.domain.fields import FieldName, ReasonCode
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.memory import MemoryEntry
from intake_agent.domain.ticket import Ticket, TicketDraft

SCHEMA_VERSION = "1"


class ChannelKind(StrEnum):
    TEXT = "text"
    VOICE = "voice"


class Speaker(StrEnum):
    CUSTOMER = "customer"
    AGENT = "agent"


class SttInfo(BaseModel):
    """How a spoken customer turn was heard (voice channel only)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    confidence: float = Field(ge=0.0, le=1.0)  # the recogniser's confidence in the words
    language: str | None  # detected language code, e.g. "en"
    audio_ms: int = Field(ge=0)  # length of the recorded utterance


class Turn(BaseModel):
    index: int
    role: Speaker
    text: str
    at: datetime
    latency_ms: int | None = None
    stt: SttInfo | None = None  # spoken customer turns only
    # Customer turn: the language it was clearly written / heard in (null when not sure). Agent
    # turn: the language the reply was written in (PRD 003; additive to schema v1).
    language: str | None = None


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
    CHANNEL = "channel"  # e.g. the terminal output closed
    KNOWLEDGE = "knowledge"  # the knowledge base couldn't be searched (PRD 004)
    MEMORY = "memory"  # the memory of earlier conversations failed (PRD 005)


class KbLookup(BaseModel):
    """A knowledge-base search the model made during a customer turn (PRD 004)."""

    turn: int  # the customer turn it answered
    query: str  # as the model wrote it
    article_ids: list[str]  # articles of the passages returned, best first; [] = nothing matched
    top_score: float | None  # the best passage's retrieval score; None when nothing matched
    titles: list[str] = []  # the articles' titles, same order as article_ids


class Recall(BaseModel):
    """What memory recalled for this conversation (PRD 005): earlier contacts filed under an order
    number or email the customer gave here, and their answer to "the same issue?"."""

    contacts: list[MemoryEntry] = []  # newest first
    asked_turn: int | None = None  # the agent turn that asked whether it is the same issue
    same_issue: bool | None = None  # the customer's answer, read by code; None: not asked/unclear


class ErrorEntry(BaseModel):
    at: datetime
    stage: ErrorStage
    kind: str
    message: str


class SummarySource(StrEnum):
    LLM = "llm"
    FALLBACK = "fallback"  # built by code from the record when the summary model failed


class Summary(BaseModel):
    """End-of-conversation summary for the support team (PRD user story 28)."""

    summary: str
    key_points: list[str]
    customer_goal: str
    next_action: str
    generated_by: SummarySource


class Metadata(BaseModel):
    app_version: str
    prompt_version: str
    models: dict[str, str]
    caps: dict[str, int]


class ConversationRecord(BaseModel):
    schema_version: Literal["1", "2"] = SCHEMA_VERSION
    conversation_id: str
    channel: ChannelKind
    status: ConversationStatus = ConversationStatus.IN_PROGRESS
    close_reason: CloseReason | None = None  # why it closed: confirmed, reask_cap, turn_cap, ...
    started_at: datetime
    ended_at: datetime | None = None
    language: str = "en"  # the conversation's current (reply) language: en, es or pt
    ticket: Ticket | None = None
    draft: TicketDraft = TicketDraft()
    missing_fields: list[FieldName] = []
    field_events: list[FieldEvent] = []
    kb_lookups: list[KbLookup] = []  # additive (PRD 004): knowledge-base searches, in order
    # Additive (PRD 005): earlier contacts memory recalled, and the ones the customer said this
    # conversation continues (the same issue).
    recall: Recall | None = None
    related_ticket_ids: list[str] = []
    previous_conversation_ids: list[str] = []
    turns: list[Turn] = []
    summary: Summary | None = None  # written at close (model or fallback); null while open
    summary_error: str | None = None  # why the model summary failed, when the fallback was used
    errors: list[ErrorEntry] = []
    metadata: Metadata
