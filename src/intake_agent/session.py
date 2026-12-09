"""Session runner: the channel-agnostic conversation loop. Saves the record after every turn.

`run(channel)` holds a whole conversation over a live channel. `start` / `step` / `end` hold it one
customer turn at a time (PRD 002, ADR-I): each call returns the agent's replies and a
`SessionSnapshot` that is all the next call needs, so a fresh runner can take the next turn (one
HTTP request = one turn, no server memory). Both paths run the same turn code.
"""

import asyncio
import contextlib
import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

from intake_agent import __version__
from intake_agent.agent import PROMPT_VERSION, IntakeAgent, Line, Summariser, TurnOutcome, line
from intake_agent.agent.messages import field_words
from intake_agent.agent.problems import ProblemKind, TurnProblem
from intake_agent.agent.replies import closing_line, read_back, recall_line
from intake_agent.agent.summariser import interrupted_summary
from intake_agent.channels import (
    Channel,
    ChannelClosedError,
    ChannelProblem,
    EndOfInput,
    Utterance,
)
from intake_agent.clock import Clock, IdGenerator, TicketIds
from intake_agent.domain.handoff import ReviewIntent, review_answer, review_intent, review_reference
from intake_agent.domain.intake_state import (
    Caps,
    CloseReason,
    EndReason,
    IntakeState,
    Phase,
    SubmitRefusedError,
)
from intake_agent.domain.language import DEFAULT_LANGUAGE, turn_language
from intake_agent.domain.memory import MemoryEntry, memory_keys
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    ErrorStage,
    FieldEvent,
    KbLookup,
    Metadata,
    Recall,
    Speaker,
    SttInfo,
    Turn,
)
from intake_agent.domain.ticket import (
    REQUIRED_FIELDS,
    ProposedValues,
    TicketDraft,
    apply,
    missing,
    to_ticket,
)
from intake_agent.domain.utterances import (
    is_clear_yes,
    is_farewell,
    is_plain_no,
    repair_spoken_order,
    resume_consent_only,
    same_issue_answer,
)
from intake_agent.error_log import record_error
from intake_agent.llm import ChatModelErrorKind
from intake_agent.memory import CustomerMemory
from intake_agent.storage import ConversationRepository, RecordKeeper, SavingState

# English first: the conversation switches once the customer clearly writes another language.
GREETING = line(Line.GREETING, DEFAULT_LANGUAGE)
SAVE_FAILED = line(Line.SAVE_FAILED, DEFAULT_LANGUAGE)
OUTPUT_CLOSED = "output_closed"
CORRECTION_SAVED_BY_CODE = "correction_saved_by_code"  # TASK-025 / 031, INFO
SAVED_TO_FALLBACK = line(Line.SAVED_TO_FALLBACK, DEFAULT_LANGUAGE)


class InvalidDraftError(ValueError):
    """Customer-supplied ticket fields could not be restored."""


class SessionClosedError(Exception):
    """A step was asked of a conversation that has already closed: it takes no new turns and is
    never closed (or summarised) a second time."""


class SessionSnapshot(BaseModel):
    """Everything the conversation loop keeps between two customer turns."""

    record: ConversationRecord
    state: IntakeState
    archive_events: bool = False  # signed at start; older browser sessions keep their storage mode
    saving: SavingState = SavingState()  # e.g. saves moved to the fallback store


class SessionStep(BaseModel):
    """What one step said to the customer, in order, and the conversation after it."""

    replies: list[str]
    snapshot: SessionSnapshot


@runtime_checkable
class _VoicePreview(Protocol):
    def preview_reply(self, text: str, language: str) -> None: ...


class _ReplySink(Protocol):
    """Where replies go: a live channel (`run`) or a list returned to the caller (steps)."""

    async def send(self, text: str, language: str | None = None) -> None: ...

    def take_problems(self) -> list[ChannelProblem]: ...


class _CollectedReplies:
    """Keeps the replies of one step for the caller to deliver (e.g. in an HTTP response)."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str, language: str | None = None) -> None:
        self.sent.append(text)

    def take_problems(self) -> list[ChannelProblem]:
        return []


class SessionRunner:
    def __init__(
        self,
        agent: IntakeAgent,
        repository: ConversationRepository,
        clock: Clock,
        ids: IdGenerator,
        ticket_ids: TicketIds,
        summariser: Summariser,
        caps: Caps | None = None,
        fallback_repository: ConversationRepository | None = None,
        memory: CustomerMemory | None = None,
    ) -> None:
        """`memory`: earlier conversations of returning customers (PRD 005); None = off."""
        self._agent = agent
        self._summariser = summariser
        self._repository = repository
        self._clock = clock
        self._ids = ids
        self._ticket_ids = ticket_ids
        self._caps = caps if caps is not None else Caps()
        self._fallback_repository = fallback_repository
        self._memory = memory
        self._keeper = RecordKeeper(repository, fallback_repository, clock)

    @property
    def saved_to(self) -> str | None:
        """Where the last conversation's record was finally saved; None if it couldn't be."""
        return self._keeper.saved_to

    async def start(
        self,
        kind: ChannelKind,
        models: Mapping[str, str] | None = None,
        *,
        resume_fields: ProposedValues | None = None,
        language: str = DEFAULT_LANGUAGE,
    ) -> SessionStep:
        """Open a conversation: the greeting and the snapshot to pass to the first `step`.
        `models` are the channel's own models (e.g. speech), recorded in the metadata."""
        replies = _CollectedReplies()
        record = self._new_record(kind, models or {})
        self._keeper = RecordKeeper(self._repository, self._fallback_repository, self._clock)
        state = await self._opening(replies, record, resume_fields, language)
        return SessionStep(
            replies=replies.sent,
            snapshot=self._snapshot(record, state),
        )

    async def _opening(
        self,
        channel: _ReplySink,
        record: ConversationRecord,
        fields: ProposedValues | None,
        language: str,
    ) -> IntakeState:
        if fields is None:
            await self._agent_says(channel, record, GREETING)
            return IntakeState(caps=self._caps)
        values = fields.model_dump(exclude_none=True)
        if not values or any(len(value) > 1000 for value in values.values()):
            raise InvalidDraftError("Choose an unfinished record with valid ticket fields.")
        draft, results = apply(TicketDraft(), fields)
        if not all(r.accepted for r in results):
            raise InvalidDraftError("The saved fields failed validation. Start a new ticket.")
        record.language = language
        submitted = "\n".join(f"{key}: {value}" for key, value in values.items())
        state = IntakeState(
            caps=self._caps,
            heard=(submitted,),
            draft=draft,
            phase=Phase.COLLECTING if missing(draft) else Phase.CONFIRMING,
        )
        record.field_events = [
            FieldEvent(turn=0, field=r.field, proposed=r.proposed, accepted=True) for r in results
        ]
        _sync(record, state)
        customer = await self._append(record, Speaker.CUSTOMER, submitted, language=language)
        reply, state = _continue_draft(state, language)
        await self._agent_says(channel, record, reply, reply_to=customer)
        return state

    async def step(self, snapshot: SessionSnapshot, utterance: Utterance | str) -> SessionStep:
        """One customer turn: the agent's replies (an answer, the read-back, or the closing line)
        and the conversation after it. A turn that closes the conversation also writes the
        summary and `ended_at`, so the returned record is final."""
        record, state = self._resume(snapshot)
        said = utterance if isinstance(utterance, Utterance) else Utterance(text=utterance)
        replies = _CollectedReplies()
        state = await self._handle(replies, record, state, said)
        return await self._stepped(replies, record, state)

    async def end(self, snapshot: SessionSnapshot) -> SessionStep:
        """The customer left without saying so (e.g. an "End conversation" button): close
        `abandoned` / `input_ended` like end of input in `run`, with the closing line, the summary
        and the final save."""
        record, state = self._resume(snapshot)
        replies = _CollectedReplies()
        state = await self._close(replies, record, state.input_ended())
        return await self._stepped(replies, record, state)

    async def _stepped(
        self, replies: _CollectedReplies, record: ConversationRecord, state: IntakeState
    ) -> SessionStep:
        """Finish the record if the step closed the conversation, then hand back the step."""
        if state.closed and await self._finish(replies, record):
            raise asyncio.CancelledError  # cancelled during the summary: saved, now stop
        return SessionStep(replies=replies.sent, snapshot=self._snapshot(record, state))

    def _snapshot(self, record: ConversationRecord, state: IntakeState) -> SessionSnapshot:
        return SessionSnapshot(record=record, state=state, saving=self._keeper.state)

    def _resume(self, snapshot: SessionSnapshot) -> tuple[ConversationRecord, IntakeState]:
        """Pick up a conversation from its snapshot (left untouched); refused once it closed."""
        if snapshot.state.closed or snapshot.record.ended_at is not None:
            reason = snapshot.state.close_reason or snapshot.record.close_reason
            raise SessionClosedError(f"the conversation is already closed ({reason})")
        self._keeper = RecordKeeper(
            self._repository, self._fallback_repository, self._clock, resume=snapshot.saving
        )
        return snapshot.record.model_copy(deep=True), snapshot.state

    async def run(
        self, channel: Channel, *, resume: ConversationRecord | None = None
    ) -> ConversationRecord:
        """Hold one conversation; the record is saved after every turn and once more at the end."""
        record = self._new_record(channel.kind, channel.models)
        state = IntakeState(caps=self._caps)
        self._keeper = RecordKeeper(self._repository, self._fallback_repository, self._clock)
        fields = None
        if resume is not None:
            if resume.ticket is not None or resume.status.value == "complete":
                raise InvalidDraftError("This ticket was already submitted.")
            fields = ProposedValues.model_validate(resume.draft.model_dump())
            record.previous_conversation_ids = [resume.conversation_id]
        output_open = True
        try:
            state = await self._opening(
                channel, record, fields, resume.language if resume else DEFAULT_LANGUAGE
            )
            while not state.closed:
                incoming = await channel.receive()
                self._channel_problems(channel, record)
                if isinstance(incoming, EndOfInput):
                    state = await self._close(channel, record, state.input_ended())
                else:
                    state = await self._handle(channel, record, state, incoming)
        except asyncio.CancelledError:  # Ctrl-C: asyncio.run cancels the session task
            # A close already decided (e.g. the ticket was submitted and the closing line was
            # being said) stands; only a conversation still open ends `input_ended`.
            if record.close_reason is None:
                await self._close(channel, record, state.input_ended())
            raise
        except ChannelClosedError as exc:  # nobody can read the replies any more
            output_open = False
            self._output_closed(record, state, exc)
        finally:
            interrupted = record.close_reason is not None and await self._finish(
                channel, record, output_open=output_open
            )
            if interrupted:  # saved first, then let Ctrl-C end the program
                raise asyncio.CancelledError
        return record

    async def _finish(
        self, channel: _ReplySink, record: ConversationRecord, *, output_open: bool = True
    ) -> bool:
        """Close the record for good: end time, summary, final save, and a note to the customer
        when it isn't saved in the usual place. Returns True when Ctrl-C interrupted the summary
        (the caller re-raises it, after the save)."""
        record.ended_at = self._clock.now()
        interrupted = await self._summarise(record)
        try:
            await self._remember(record)
        except asyncio.CancelledError:  # Ctrl-C while filing the note: save, then stop
            interrupted = True
        await self._keeper.save(record)
        if output_open:
            await self._say_where_saved(channel, record)
        return interrupted

    def _output_closed(
        self, record: ConversationRecord, state: IntakeState, error: ChannelClosedError
    ) -> None:
        """The customer can't be reached: close `abandoned` unless a close was already decided."""
        self._error(record, ErrorStage.CHANNEL, OUTPUT_CLOSED, str(error))
        if record.close_reason is None:
            ended = state.input_ended()
            record.status, record.close_reason = ended.status, ended.close_reason

    async def _say_where_saved(self, channel: _ReplySink, record: ConversationRecord) -> None:
        """Tell the customer when the record isn't in the usual place, or wasn't saved at all."""
        saved_to = self._keeper.saved_to
        if saved_to is not None and not self._keeper.on_fallback:
            return
        language = record.language
        if saved_to is None:
            note = line(Line.SAVE_FAILED, language)
        else:
            note = line(Line.SAVED_TO_FALLBACK, language, location=saved_to)
        errors_before = len(record.errors)
        try:
            await channel.send(note, language)
            self._channel_problems(channel, record)
        except ChannelClosedError as exc:
            self._error(record, ErrorStage.CHANNEL, OUTPUT_CLOSED, str(exc))
        if len(record.errors) > errors_before:  # the final save happened before the note
            await self._keeper.save(record)

    def _channel_problems(self, channel: _ReplySink, record: ConversationRecord) -> None:
        """Record what the channel recovered from (speech not understood, voice unavailable)."""
        for problem in channel.take_problems():
            level = logging.WARNING if problem.failure else logging.INFO
            self._error(record, problem.stage, problem.kind, problem.message, level)

    def _error(
        self,
        record: ConversationRecord,
        stage: ErrorStage,
        kind: str,
        message: str,
        level: int = logging.WARNING,
    ) -> None:
        record_error(record, self._clock.now(), stage, kind, message, level=level)

    async def _handle(
        self, channel: _ReplySink, record: ConversationRecord, state: IntakeState, said: Utterance
    ) -> IntakeState:
        """One customer turn, in three stages (docs/architecture.md §3a): the turn is recorded;
        code answers it when no model call is needed; otherwise the model takes the turn, and
        code's backstops and reply follow."""
        customer_turn, state = await self._begin_turn(record, state, said)
        state, answered = await self._answer_without_model(channel, record, state, customer_turn)
        if answered:
            return state
        return await self._model_turn(channel, record, state, customer_turn)

    async def _begin_turn(
        self, record: ConversationRecord, state: IntakeState, said: Utterance
    ) -> tuple[Turn, IntakeState]:
        """The customer's words go into the transcript (with the conversation language, which an
        unclear turn keeps), and the intake state starts a turn on them, a spoken order number
        repaired ("N G 4 8 2…"), and the agent's last reply known (the question it answers)."""
        agent_turns = [t for t in record.turns if t.role is Speaker.AGENT]
        last_reply = agent_turns[-1].text if agent_turns else ""
        heard_as = said.stt.language if said.stt is not None else None
        shown = turn_language(said.text, heard_as=heard_as)  # None when the turn isn't clear
        record.language = shown or record.language  # sticky: an unclear turn keeps it
        customer_turn = await self._append(
            record, Speaker.CUSTOMER, said.text, stt=said.stt, language=shown
        )
        started = state.begin_turn(repair_spoken_order(said.text, heard_as), last_reply=last_reply)
        return customer_turn, started

    async def _answer_without_model(
        self, channel: _ReplySink, record: ConversationRecord, state: IntakeState, customer: Turn
    ) -> tuple[IntakeState, bool]:
        """Turns code answers itself, checked in this order: a request for a person, or a yes to
        the offer of one (review requested); a no to that offer (back to the ticket); frustration
        with the chat (the offer); a goodbye; a bare no to the read-back (what to change?); a plain
        yes to it (submitted). True when code answered; else the state goes on to the model (an
        unanswered offer is withdrawn)."""
        text = state.utterance
        intent = review_intent(text, state.heard[:-1])
        answer = review_answer(text) if state.review_offered else None
        if intent is ReviewIntent.REQUEST or answer is True:
            state = self._stated_correction(record, state, turn=customer.index)
            return await self._request_review(channel, record, state, customer), True
        if state.review_offered:
            state = state.model_copy(update={"review_offered": False})
            if answer is False:
                state = state.model_copy(update={"review_declined": True})
                if state.missing:
                    reply = field_words(state.missing[0], record.language).question
                else:
                    reply = read_back(state.draft, record.language)
                    state = state.read_back_given()
                await self._agent_says(channel, record, reply, reply_to=customer)
                return state, True
        if (
            intent is ReviewIntent.FRUSTRATION
            and state.customer_turns < state.caps.max_customer_turns
        ):
            state = self._stated_correction(record, state, turn=customer.index)
            state = state.model_copy(update={"review_offered": True, "answers_read_back": False})
            offer = line(Line.REVIEW_OFFER, record.language)
            await self._agent_says(channel, record, offer, reply_to=customer)
            return state, True
        # A goodbye with a clear yes to the read-back ("ok, thanks, bye") confirms it (TASK-072).
        yes_to_read_back = state.answers_read_back and is_clear_yes(text)
        if is_farewell(text) and not yes_to_read_back:  # a plain goodbye needs no model call
            return await self._close(channel, record, state.end(EndReason.CUSTOMER_LEFT)), True
        if state.answers_read_back and is_plain_no(text):  # TASK-074: not the read-back again
            await self._agent_says(
                channel, record, line(Line.WHAT_TO_CHANGE, record.language), reply_to=customer
            )
            return state.read_back_disputed(), True
        if state.confirmed_by_reply:  # a plain yes to the read-back: no model call needed
            # Refused (a gap between the checks, TASK-072): the model takes the turn instead.
            with contextlib.suppress(SubmitRefusedError):
                return await self._close(channel, record, state.submit(), reply_to=customer), True
        return state, False

    async def _model_turn(
        self, channel: _ReplySink, record: ConversationRecord, state: IntakeState, customer: Turn
    ) -> IntakeState:
        """A turn the model takes. An answer to "same issue or new?" is read first: the same
        unfinished case gets its category and urgency back, and a bare consent is answered by
        code. Then the model's tool loop, code's backstops, and the reply."""
        before = state.draft
        answered_recall = _read_recall_answer(record, state.utterance)
        if answered_recall:
            state, answered = await self._resume_recalled(channel, record, state, customer)
            if answered:
                return state
        confirming = state.phase is Phase.CONFIRMING  # a read-back stands for this answer
        outcome = await self._agent.respond(
            state,
            history=record.turns[:-1],
            field_events=record.field_events,
            language=record.language,
            recall=record.recall,
            preview=(lambda text: channel.preview_reply(text, record.language))
            if isinstance(channel, _VoicePreview)
            else None,
        )
        state = self._backstops(record, outcome, customer, confirming, answered_recall)
        return await self._respond(channel, record, state, outcome, customer, before)

    async def _resume_recalled(
        self, channel: _ReplySink, record: ConversationRecord, state: IntakeState, customer: Turn
    ) -> tuple[IntakeState, bool]:
        """The same issue as an unfinished earlier case (no ticket yet): its category and urgency
        come back through the validated update. A message that only consents ("sí, continuemos")
        gets code's next question or the read-back; True when code answered."""
        recall = record.recall
        if not (recall and recall.same_issue and recall.contacts[0].ticket_id is None):
            return state, False
        contact = recall.contacts[0]
        state, restored = state.update(
            ProposedValues(
                category=contact.category if state.draft.category is None else None,
                urgency=contact.urgency if state.draft.urgency is None else None,
            )
        )
        record.field_events.extend(
            FieldEvent(
                turn=customer.index,
                field=r.field,
                proposed=r.proposed,
                accepted=r.accepted,
                reason_code=r.reason_code,
            )
            for r in restored
        )
        if not resume_consent_only(state.utterance):
            return state, False
        reply, state = _continue_draft(state, record.language)
        _sync(record, state)
        await self._agent_says(channel, record, reply, reply_to=customer)
        return state, True

    def _backstops(
        self,
        record: ConversationRecord,
        outcome: TurnOutcome,
        customer: Turn,
        confirming: bool,
        answered_recall: bool,
    ) -> IntakeState:
        """The model's turn into the record, then code's backstops: a value the customer stated
        that the model left unsaved is saved (TASK-025); a clear yes to the read-back the model
        left unsubmitted submits (TASK-031); the turn's caps are counted."""
        _apply_outcome(record, outcome, turn_index=customer.index)
        for problem in outcome.problems:
            self._turn_problem(record, problem)
        call_cap_hit = any(p.kind is ProblemKind.LLM_CALL_CAP_EXCEEDED for p in outcome.problems)
        state = outcome.state
        if not (outcome.model_busy or outcome.model_failed):
            state = self._stated_correction(record, state, turn=customer.index)
            # A question it answered from the knowledge base is said first, and the ticket read
            # back again.
            if confirming and not state.closed and state.confirmed_by_yes and not outcome.lookups:
                # A refusal here is a gap between the two checks, never the customer's fault:
                # the ticket stays open and is read back again (TASK-072).
                with contextlib.suppress(SubmitRefusedError):
                    state = state.submit()
        return state.end_turn(
            call_cap_hit=call_cap_hit,
            model_failed=outcome.model_failed,
            model_busy=outcome.model_busy,
            answered_question=bool(outcome.lookups),
            answered_recall=answered_recall,
        )

    async def _respond(
        self,
        channel: _ReplySink,
        record: ConversationRecord,
        state: IntakeState,
        outcome: TurnOutcome,
        customer: Turn,
        before: TicketDraft,
    ) -> IntakeState:
        """What the customer hears after the model's turn: the closing line when it closed; code's
        offer of a person when the model heard a request or frustration (TASK-054); else the
        read-back, a recall line or the model's reply (`_reply`)."""
        if state.closed:
            return await self._close(channel, record, state, reply_to=customer)
        if outcome.review_offer is not None:
            state = state.model_copy(update={"review_offered": True, "answers_read_back": False})
            _sync(record, state)
            offer = (
                Line.REVIEW_OFFER_REQUESTED
                if outcome.review_offer == "asked_for_a_person"
                else Line.REVIEW_OFFER
            )
            await self._agent_says(channel, record, line(offer, record.language), reply_to=customer)
            return state
        recalled = await self._recall(record, before=before, after=state.draft)
        reply, state = self._reply(record, state, outcome, recalled)
        _sync(record, state)
        await self._agent_says(channel, record, reply, reply_to=customer)
        return state

    async def _request_review(
        self, channel: _ReplySink, record: ConversationRecord, state: IntakeState, customer: Turn
    ) -> IntakeState:
        requested = state.request_review()
        record.schema_version = "2"
        _sync(record, requested)
        await self._keeper.save(record)
        if self.saved_to is None:
            # Leave the draft open so the customer can retry the same request.
            _sync(record, state)
            reply = line(Line.REVIEW_FAILED, record.language)
            requested = state.model_copy(update={"review_offered": True})
        elif self.saved_to == "postgres-events":
            reply = line(
                Line.REVIEW_SAVED,
                record.language,
                reference=review_reference(record.conversation_id),
            )
        else:
            reply = line(Line.REVIEW_LOCAL, record.language)
        await self._agent_says(channel, record, reply, reply_to=customer)
        return requested

    def _stated_correction(
        self, record: ConversationRecord, state: IntakeState, *, turn: int
    ) -> IntakeState:
        """A value the customer stated explicitly in answer to the read-back ("the urgency is high,
        not medium", "the category is a wrong item") that the model's turn left unsaved is saved by
        code, through the same validated update (TASK-025, TASK-031); code's read-back then shows
        it for the customer to confirm. Only for turns the model answered: a busy turn is resent.
        Noted at INFO, one entry per field."""
        state, results = state.save_stated_values()
        if not results:
            return state
        record.field_events.extend(
            FieldEvent(
                turn=turn,
                field=r.field,
                proposed=r.proposed,
                accepted=r.accepted,
                reason_code=r.reason_code,
            )
            for r in results
        )
        _sync(record, state)
        for result in results:
            if not result.accepted:
                continue
            message = f"{result.field} stated by the customer and not saved by the model"
            self._error(record, ErrorStage.LLM, CORRECTION_SAVED_BY_CODE, message, logging.INFO)
        return state

    def _reply(
        self,
        record: ConversationRecord,
        state: IntakeState,
        outcome: TurnOutcome,
        recalled: list[MemoryEntry],
    ) -> tuple[str, IntakeState]:
        """What the agent says this turn: code's read-back when due, code's recall line when
        memory found an earlier contact, else the model's reply."""
        if state.needs_read_back:  # code reads the ticket back: the confirmation applies to it
            # A knowledge answer given this turn is said first, then an earlier contact memory
            # found; the read-back stays last.
            told = self._recall_line(record, recalled, ask=False)
            parts = (outcome.kb_answer, told, read_back(state.draft, record.language))
            return " ".join(part for part in parts if part), state.read_back_given()
        if recalled:  # code says it once, instead of the model's next question
            return self._recall_reply(record, recalled, outcome), state
        return _without_stale_question(outcome.reply, state, record.language), state

    async def _recall(
        self, record: ConversationRecord, *, before: TicketDraft, after: TicketDraft
    ) -> list[MemoryEntry]:
        """Earlier contacts filed under an order number or email accepted this turn (PRD 005):
        accepted means validated and heard from the customer, so memory is only ever looked up
        with the customer's own identifiers. Returns the contacts not recalled before."""
        if self._memory is None:
            return []
        known_keys = memory_keys(before)
        new_keys = [key for key in memory_keys(after) if key not in known_keys]
        if not new_keys:
            return []
        recalled = await self._memory.recall(
            new_keys, exclude=record.conversation_id, verify_with=memory_keys(after)
        )
        if recalled.problem is not None:
            problem = recalled.problem
            self._error(record, ErrorStage.MEMORY, problem.kind, problem.message)
        known = record.recall.contacts if record.recall is not None else []
        seen = {contact.conversation_id for contact in known}
        fresh = [entry for entry in recalled.entries if entry.conversation_id not in seen]
        # An email given after the order number can match a contact already recalled: the brief
        # may then use its issue line; nothing more is said (TASK-024).
        matched = {e.conversation_id for e in recalled.entries if e.email_matched}
        if known and matched & seen:
            known = [
                c.model_copy(update={"email_matched": True}) if c.conversation_id in matched else c
                for c in known
            ]
            record.recall = (record.recall or Recall()).model_copy(update={"contacts": known})
        if fresh:
            contacts = sorted([*known, *fresh], key=lambda c: c.closed_at, reverse=True)
            recall = record.recall or Recall()
            record.recall = recall.model_copy(update={"contacts": contacts})
        return fresh

    def _recall_line(
        self, record: ConversationRecord, recalled: list[MemoryEntry], *, ask: bool
    ) -> str:
        if not recalled:
            return ""
        today = self._clock.now().date()
        return recall_line(recalled[0], today=today, language=record.language, ask=ask)

    def _recall_reply(
        self, record: ConversationRecord, recalled: list[MemoryEntry], outcome: TurnOutcome
    ) -> str:
        """The first recall asks whether this is the same issue (the next customer turn answers
        it); a later one, e.g. by the email, only says it before the model's reply."""
        recall = record.recall
        if recall is None or recall.asked_turn is not None:
            return f"{self._recall_line(record, recalled, ask=False)} {outcome.reply}".strip()
        recall.asked_turn = len(record.turns)  # the agent turn about to be said
        parts = (outcome.kb_answer, self._recall_line(record, recalled, ask=True))
        return " ".join(part for part in parts if part)

    async def _remember(self, record: ConversationRecord) -> None:
        """File the closed conversation's note for its next conversation (PRD 005)."""
        if self._memory is None:
            return
        problem = await self._memory.remember(record)
        if problem is not None:
            self._error(record, ErrorStage.MEMORY, problem.kind, problem.message)

    def _turn_problem(self, record: ConversationRecord, problem: TurnProblem) -> None:
        """Record what went wrong in the agent's turn: an outage (model, knowledge base) at
        WARNING, a model slip the turn recovered from at INFO."""
        if problem.kind is ProblemKind.KNOWLEDGE_SEARCH_FAILED:
            self._error(record, ErrorStage.KNOWLEDGE, problem.kind, problem.message)
            return
        failure = isinstance(problem.kind, ChatModelErrorKind)  # the model is down or slow
        level = logging.WARNING if failure else logging.INFO
        self._error(record, ErrorStage.LLM, problem.kind, problem.message, level)

    async def _close(
        self,
        channel: _ReplySink,
        record: ConversationRecord,
        state: IntakeState,
        reply_to: Turn | None = None,
    ) -> IntakeState:
        """Store the outcome (and the ticket, when confirmed) and say why the conversation ends."""
        if state.close_reason is CloseReason.CONFIRMED:
            record.ticket = to_ticket(
                state.draft, self._ticket_ids.ticket_id(record.conversation_id)
            )
        _sync(record, state)
        if state.close_reason is None:
            raise ValueError("only a closed intake state can be closed")
        added = {
            name: str(getattr(state.draft, name.value)) for name in state.changed_since_read_back
        }
        line = closing_line(
            state.close_reason,
            missing=state.missing,
            ticket_id=record.ticket.ticket_id if record.ticket else None,
            language=record.language,
            added=added if state.close_reason is CloseReason.CONFIRMED else None,
        )
        await self._agent_says(channel, record, line, reply_to=reply_to)
        return state

    async def _agent_says(
        self,
        channel: _ReplySink,
        record: ConversationRecord,
        text: str,
        reply_to: Turn | None = None,
    ) -> None:
        at = self._clock.now()  # reply ready: speaking it (voice playback) is not latency
        language = record.language  # the voice speaks it with this language's voice
        await channel.send(text, language)  # first: a reply that never reached the customer
        self._channel_problems(channel, record)  # isn't stored
        await self._append(record, Speaker.AGENT, text, reply_to, at=at, language=language)

    async def _append(
        self,
        record: ConversationRecord,
        role: Speaker,
        text: str,
        reply_to: Turn | None = None,
        stt: SttInfo | None = None,
        at: datetime | None = None,
        language: str | None = None,
    ) -> Turn:
        """Add a turn (at `at`, default now) and save; a reply records its latency since the turn
        it answers."""
        at = at if at is not None else self._clock.now()
        latency_ms = None if reply_to is None else _milliseconds_between(reply_to.at, at)
        turn = Turn(
            index=len(record.turns),
            role=role,
            text=text,
            at=at,
            latency_ms=latency_ms,
            stt=stt,
            language=language,
        )
        record.turns.append(turn)
        await self._keeper.save(record)
        return turn

    async def _summarise(self, record: ConversationRecord) -> bool:
        """Every close gets a summary: the model's, or the fallback built from the record.
        Returns True when Ctrl-C interrupted the summary call (the caller re-raises it)."""
        interrupted = False
        try:
            outcome = await self._summariser.summarise(record)
        except asyncio.CancelledError:
            outcome, interrupted = interrupted_summary(record), True
        record.summary = outcome.summary
        if outcome.fallback is not None:  # not a failure: another model wrote it
            note = f"summary {outcome.fallback.note}"
            self._error(record, ErrorStage.LLM, ProblemKind.MODEL_FALLBACK, note, logging.INFO)
        if outcome.problem is not None:
            problem = outcome.problem
            record.summary_error = f"{problem.kind}: {problem.message}"
            self._error(record, ErrorStage.LLM, problem.kind, problem.message)
        return interrupted

    def _new_record(self, kind: ChannelKind, models: Mapping[str, str]) -> ConversationRecord:
        return ConversationRecord(
            conversation_id=self._ids.new_id(),
            channel=kind,
            started_at=self._clock.now(),
            missing_fields=missing(TicketDraft()),
            metadata=Metadata(
                app_version=__version__,
                prompt_version=PROMPT_VERSION,
                models={
                    "chat": self._agent.model_id,
                    "summary": self._summariser.model_id,
                    **models,  # e.g. the voice channel's speech models
                },
                caps={
                    "max_llm_calls_per_turn": self._agent.max_llm_calls,
                    **self._caps.model_dump(),
                },
            ),
        )


def _sync(record: ConversationRecord, state: IntakeState) -> None:
    """Copy what the intake state decided into the stored record."""
    record.draft = state.draft
    record.missing_fields = state.missing
    record.status = state.status
    record.close_reason = state.close_reason


def _read_recall_answer(record: ConversationRecord, said: str) -> bool:
    """The customer's answer to "the same issue, or something new?" (asked by the agent turn just
    before theirs), read by code: the same issue links the new record to the earlier contact.
    True when the message answered it (that turn isn't a re-ask of the field being asked for)."""
    recall = record.recall
    asked_last = recall is not None and recall.asked_turn == len(record.turns) - 2
    if recall is None or not asked_last or not recall.contacts:
        return False
    recall.same_issue = same_issue_answer(said)
    if recall.same_issue:
        earlier = recall.contacts[0]
        record.previous_conversation_ids = [earlier.conversation_id]
        record.related_ticket_ids = [earlier.ticket_id] if earlier.ticket_id else []
    return recall.same_issue is not None


def _apply_outcome(record: ConversationRecord, outcome: TurnOutcome, turn_index: int) -> None:
    """Copy the domain-validated result of one agent turn into the record."""
    _sync(record, outcome.state)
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
    record.kb_lookups.extend(
        KbLookup(turn=turn_index, **lookup.model_dump()) for lookup in outcome.lookups
    )


def _milliseconds_between(start: datetime, end: datetime) -> int:
    return round((end - start).total_seconds() * 1000)


def _continue_draft(state: IntakeState, language: str) -> tuple[str, IntakeState]:
    if not state.missing:
        return read_back(state.draft, language), state.read_back_given()
    question = field_words(state.missing[0], language).question
    return f"{line(Line.RESTORED, language)} {question}", state


def _without_stale_question(reply: str, state: IntakeState, language: str) -> str:
    """The reply was written before code saved what the model left unsaved (TASK-025), so it can
    end with the question for a field that is now filled ("¿Me puede decir su número de
    pedido?" right after the customer gave it). That question becomes the one for the next
    missing field (TASK-060)."""
    if not state.missing:
        return reply
    for field in REQUIRED_FIELDS:
        if field in state.missing:
            continue
        question = field_words(field, language).question
        if reply.rstrip().endswith(question):
            head = reply.rstrip()[: -len(question)].rstrip()
            next_question = field_words(state.missing[0], language).question
            return f"{head} {next_question}".strip()
    return reply
