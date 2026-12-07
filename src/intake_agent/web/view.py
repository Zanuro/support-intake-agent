"""What the page shows of a conversation (pure): the ticket in customer words, what is missing,
the status, the articles the latest answer came from and, once confirmed, the ticket id."""

from pydantic import BaseModel

from intake_agent.domain.fields import FIELD_SPECS, SPECS_BY_NAME, FieldName
from intake_agent.domain.intake_state import CloseReason, ConversationStatus, Phase
from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.session import SessionSnapshot


class FieldView(BaseModel):
    name: FieldName
    label: str  # e.g. "kind of problem"
    value: str | None  # accepted value in customer words, e.g. "a damaged item"; None = not yet
    required: bool


class SessionView(BaseModel):
    conversation_id: str
    status: ConversationStatus
    phase: Phase
    close_reason: CloseReason | None
    fields: list[FieldView]
    missing: list[str]  # labels of the required fields still missing, in asking order
    ticket_id: str | None
    language: str  # the conversation's language (en / es / pt): the page speaks replies in it
    # Titles of the knowledge-base articles searched on the latest customer turn (PRD 004): the
    # page shows "Sources: …" under that turn's reply.
    sources: list[str] = []


def session_view(snapshot: SessionSnapshot) -> SessionView:
    record, state = snapshot.record, snapshot.state
    draft = state.draft.model_dump()
    return SessionView(
        conversation_id=record.conversation_id,
        status=record.status,
        phase=state.phase,
        close_reason=record.close_reason,
        fields=[
            FieldView(
                name=spec.name,
                label=spec.label,
                value=None if draft[spec.name] is None else spec.say(str(draft[spec.name])),
                required=spec.required,
            )
            for spec in FIELD_SPECS
        ],
        missing=[SPECS_BY_NAME[field].label for field in state.missing],
        ticket_id=record.ticket.ticket_id if record.ticket else None,
        language=record.language,
        sources=_latest_sources(record),
    )


def _latest_sources(record: ConversationRecord) -> list[str]:
    customer_turns = [turn.index for turn in record.turns if turn.role is Speaker.CUSTOMER]
    if not customer_turns:
        return []
    latest = customer_turns[-1]
    titles = (
        title for lookup in record.kb_lookups if lookup.turn == latest for title in lookup.titles
    )
    reply = " ".join(t.text for t in record.turns if t.index > latest and t.role is Speaker.AGENT)
    return list(dict.fromkeys(title for title in titles if title.casefold() in reply.casefold()))
