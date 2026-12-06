"""A closed conversation as the runner stores it, shared by the summary integration tests."""

from datetime import UTC, datetime

from intake_agent.agent.replies import read_back
from intake_agent.domain.intake_state import CloseReason, ConversationStatus
from intake_agent.domain.record import ChannelKind, ConversationRecord, Metadata, Speaker, Turn
from intake_agent.domain.ticket import Ticket, TicketDraft


def closed_conversation() -> ConversationRecord:
    """A complete conversation as the runner stores it, about to be summarised."""
    at = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    draft = TicketDraft(
        order_number="NG-246810",
        description="The sleeping bag zipper arrived broken",
        category="damaged_item",
        urgency="high",
    )
    lines = [
        (Speaker.AGENT, "Hi, this is Nimbus Gear support. What's your order number?"),
        (Speaker.CUSTOMER, "Order NG-246810: the sleeping bag zipper arrived broken. High."),
        (Speaker.AGENT, read_back(draft)),
        (Speaker.CUSTOMER, "yes"),
        (Speaker.AGENT, "Thank you, your ticket is submitted. Your ticket number is TKT-7K4Q2M."),
    ]
    return ConversationRecord(
        conversation_id="integration",
        channel=ChannelKind.TEXT,
        status=ConversationStatus.COMPLETE,
        close_reason=CloseReason.CONFIRMED,
        started_at=at,
        ticket=Ticket(ticket_id="TKT-7K4Q2M", **draft.model_dump()),
        draft=draft,
        missing_fields=[],
        turns=[Turn(index=i, role=role, text=text, at=at) for i, (role, text) in enumerate(lines)],
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )
