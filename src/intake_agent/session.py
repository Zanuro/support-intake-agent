"""Session runner: the channel-agnostic conversation loop. Saves the record after every turn."""

import asyncio
from datetime import datetime

from intake_agent import __version__
from intake_agent.agent import PROMPT_VERSION, IntakeAgent, TurnOutcome
from intake_agent.channels import Channel, EndOfInput
from intake_agent.clock import Clock, IdGenerator
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    ConversationStatus,
    ErrorEntry,
    ErrorStage,
    FieldEvent,
    Metadata,
    Speaker,
    Turn,
)
from intake_agent.domain.ticket import TicketDraft, missing, to_ticket
from intake_agent.storage import ConversationRepository, StorageError

GREETING = (
    "Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how "
    "urgent it is. Let's start with your order number: it looks like NG-123456."
)
CLOSING = "Your request for order {order_number} is logged. Thanks for contacting Nimbus Gear!"
ABANDONED = "Okay, we'll stop here. What you've told me so far is saved. Goodbye!"
SAVE_FAILED = (
    "Sorry, I couldn't save our conversation because of a technical problem. "
    "Please contact Nimbus Gear support directly so nothing gets lost."
)
STORAGE_WRITE_FAILED = "write_failed"


class SessionRunner:
    def __init__(
        self,
        agent: IntakeAgent,
        repository: ConversationRepository,
        clock: Clock,
        ids: IdGenerator,
    ) -> None:
        self._agent = agent
        self._repository = repository
        self._clock = clock
        self._ids = ids

    async def run(self, channel: Channel) -> ConversationRecord:
        """Hold one conversation; the record is saved after every turn and once more at the end."""
        record = self._new_record(channel.kind)
        try:
            await self._agent_says(channel, record, GREETING)
            while record.status is ConversationStatus.IN_PROGRESS:
                incoming = await channel.receive()
                if isinstance(incoming, EndOfInput):
                    await self._close_abandoned(channel, record)
                else:
                    await self._handle(channel, record, incoming.text)
        except asyncio.CancelledError:  # Ctrl-C: asyncio.run cancels the session task
            await self._close_abandoned(channel, record)
            raise
        finally:
            record.ended_at = self._clock.now()
            if not await self._save(record):
                await channel.send(SAVE_FAILED)
        return record

    async def _handle(self, channel: Channel, record: ConversationRecord, text: str) -> None:
        customer_turn = await self._append(record, Speaker.CUSTOMER, text)
        outcome = await self._agent.respond(
            record.draft, text, history=record.turns[:-1], field_events=record.field_events
        )
        _apply_outcome(record, outcome, turn_index=len(record.turns) - 1)
        record.errors.extend(
            ErrorEntry(at=self._clock.now(), stage=ErrorStage.LLM, kind=p.kind, message=p.message)
            for p in outcome.problems
        )
        await self._agent_says(channel, record, outcome.reply, reply_to=customer_turn)
        if not record.missing_fields:
            await self._close_complete(channel, record)

    async def _close_complete(self, channel: Channel, record: ConversationRecord) -> None:
        ticket = to_ticket(record.draft, self._ids.new_id())
        record.ticket = ticket
        record.status = ConversationStatus.COMPLETE
        await self._agent_says(channel, record, CLOSING.format(order_number=ticket.order_number))

    async def _close_abandoned(self, channel: Channel, record: ConversationRecord) -> None:
        record.status = ConversationStatus.ABANDONED
        await self._agent_says(channel, record, ABANDONED)

    async def _agent_says(
        self,
        channel: Channel,
        record: ConversationRecord,
        text: str,
        reply_to: Turn | None = None,
    ) -> None:
        await self._append(record, Speaker.AGENT, text, reply_to)
        await channel.send(text)

    async def _append(
        self, record: ConversationRecord, role: Speaker, text: str, reply_to: Turn | None = None
    ) -> Turn:
        """Add a turn and save; a reply records its latency since the turn it answers."""
        at = self._clock.now()
        latency_ms = None if reply_to is None else _milliseconds_between(reply_to.at, at)
        turn = Turn(index=len(record.turns), role=role, text=text, at=at, latency_ms=latency_ms)
        record.turns.append(turn)
        await self._save(record)
        return turn

    async def _save(self, record: ConversationRecord) -> bool:
        """Save the record; a failure is recorded in `errors[]` and never stops the conversation."""
        try:
            await self._repository.save(record)
        except StorageError as exc:
            error = ErrorEntry(
                at=self._clock.now(),
                stage=ErrorStage.STORAGE,
                kind=STORAGE_WRITE_FAILED,
                message=str(exc),
            )
            record.errors.append(error)
            return False
        return True

    def _new_record(self, channel: ChannelKind) -> ConversationRecord:
        return ConversationRecord(
            conversation_id=self._ids.new_id(),
            channel=channel,
            started_at=self._clock.now(),
            missing_fields=missing(TicketDraft()),
            metadata=Metadata(
                app_version=__version__,
                prompt_version=PROMPT_VERSION,
                models={"chat": self._agent.model_id},
                caps={"max_llm_calls_per_turn": self._agent.max_llm_calls},
            ),
        )


def _apply_outcome(record: ConversationRecord, outcome: TurnOutcome, turn_index: int) -> None:
    """Copy the domain-validated result of one agent turn into the record."""
    record.draft = outcome.draft
    record.missing_fields = missing(outcome.draft)
    record.field_events.extend(
        FieldEvent(
            turn=turn_index,
            field=r.field,
            proposed=r.proposed,
            accepted=r.accepted,
            reason_code=r.reason_code,
        )
        for r in outcome.field_results
    )


def _milliseconds_between(start: datetime, end: datetime) -> int:
    return round((end - start).total_seconds() * 1000)
