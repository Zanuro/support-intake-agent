"""Intake state: the conversation lifecycle (docs/architecture.md § 4) as pure transitions.

Code, not the prompt, owns the phase, the confirmation gate and the caps (ADR-A). Every method
returns a new state; nothing here does I/O.
"""

from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import (
    SPECS_BY_NAME,
    Category,
    FieldName,
    InvalidFieldValueError,
    ReasonCode,
    answered_category,
    answered_urgency,
    category_mentions,
    declared_urgency,
    manipulates_urgency,
    mentions_urgency,
    normalise_description,
    phrase_key,
    prefixed_orders,
)
from intake_agent.domain.ticket import FieldResult, ProposedValues, TicketDraft, apply, missing
from intake_agent.domain.utterances import (
    arrival_category,
    asks_only_urgency,
    corrects_order,
    declared_category,
    described_damage,
    gives_an_answer,
    is_clear_yes,
    is_plain_yes,
    stated_values,
)

# Words too common to show that two sentences are about the same thing.
_SMALL_WORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "my",
        "i",
        "it",
        "is",
        "was",
        "with",
        "of",
        "to",
        "and",
        "on",
        "in",
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "mi",
        "es",
        "con",
        "de",
        "y",
        "en",
        "o",
        "os",
        "as",
        "um",
        "uma",
        "meu",
        "minha",
        "e",
        "com",
        "do",
        "da",
    ]
)


class Phase(StrEnum):
    COLLECTING = "collecting"
    CONFIRMING = "confirming"
    CLOSED = "closed"


class ConversationStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    ABANDONED = "abandoned"
    FAILED = "failed"


class CloseReason(StrEnum):
    """Why the conversation closed; stored in the record next to `status`."""

    HUMAN_REVIEW = "human_review"
    CONFIRMED = "confirmed"
    REASK_CAP = "reask_cap"
    TURN_CAP = "turn_cap"
    LLM_CALL_CAP = "llm_call_cap"
    CUSTOMER_LEFT = "customer_left"
    CANNOT_PROVIDE = "cannot_provide"
    OUT_OF_SCOPE = "out_of_scope"
    INPUT_ENDED = "input_ended"  # EOF or Ctrl-C
    MODEL_FAILURE = "model_failure"  # the model failed on several turns in a row


class EndReason(StrEnum):
    """Reasons the model may give for `end_conversation` (a subset of `CloseReason`)."""

    CUSTOMER_LEFT = CloseReason.CUSTOMER_LEFT.value
    CANNOT_PROVIDE = CloseReason.CANNOT_PROVIDE.value
    OUT_OF_SCOPE = CloseReason.OUT_OF_SCOPE.value


_STATUS_BY_REASON = {
    CloseReason.HUMAN_REVIEW: ConversationStatus.INCOMPLETE,
    CloseReason.CONFIRMED: ConversationStatus.COMPLETE,
    CloseReason.REASK_CAP: ConversationStatus.INCOMPLETE,
    CloseReason.TURN_CAP: ConversationStatus.INCOMPLETE,
    CloseReason.LLM_CALL_CAP: ConversationStatus.INCOMPLETE,
    CloseReason.CUSTOMER_LEFT: ConversationStatus.ABANDONED,
    CloseReason.CANNOT_PROVIDE: ConversationStatus.INCOMPLETE,
    CloseReason.OUT_OF_SCOPE: ConversationStatus.INCOMPLETE,
    CloseReason.INPUT_ENDED: ConversationStatus.ABANDONED,
    CloseReason.MODEL_FAILURE: ConversationStatus.FAILED,
}


class Refusal(StrEnum):
    """Why `submit` or `end` was refused; returned to the model and recorded in `errors[]`."""

    FIELDS_MISSING = "fields_missing"
    NOT_READ_BACK = "not_read_back"
    CHANGED_SINCE_READ_BACK = "changed_since_read_back"
    NO_CLEAR_YES = "no_clear_yes"
    NOTHING_MISSING = "nothing_missing"
    ALREADY_CLOSED = "already_closed"


class TransitionRefusedError(ValueError):
    """A requested transition breaks a closing rule; the state is unchanged."""

    def __init__(self, reason_code: Refusal, message: str) -> None:
        super().__init__(f"{reason_code}: {message}")
        self.reason_code = reason_code
        self.message = message


class SubmitRefusedError(TransitionRefusedError):
    """`submit` before the ticket is complete, read back and confirmed."""


class EndRefusedError(TransitionRefusedError):
    """`end` with a reason that doesn't fit the state."""


class Caps(BaseModel):
    """Bounds that turn a stuck conversation into a graceful close (PRD contract 6)."""

    model_config = ConfigDict(frozen=True)

    max_reasks_per_field: int = 3  # turns that leave the field being asked for still missing
    max_customer_turns: int = 20
    # Consecutive turns in which the model hit the per-turn LLM-call cap (one hit gets a
    # fallback reply; a second in a row means the model is stuck on this conversation).
    max_call_cap_turns: int = 2
    # Consecutive turns on which the model could not be reached even after a retry: the
    # customer gets an apology each time, then the conversation closes `failed`.
    max_model_failures: int = 3


class IntakeState(BaseModel):
    model_config = ConfigDict(frozen=True)

    caps: Caps = Caps()
    draft: TicketDraft = TicketDraft()
    phase: Phase = Phase.COLLECTING
    utterance: str = ""  # the customer message this turn answers
    heard: tuple[str, ...] = ()  # every customer message so far: proposed values must be in it
    turn_results: tuple[FieldResult, ...] = ()  # field results of the current turn
    read_back: TicketDraft | None = None  # the draft the customer was last asked to confirm
    review_offered: bool = False
    review_declined: bool = False  # the customer said no to an offer: the model can't re-offer
    # The read-back was the last thing the customer heard (set when it is given, cleared when
    # the customer answers). Only the turn that answers it may confirm: a yes after any other
    # agent reply (say, the model claiming a change it never saved) confirms nothing.
    awaiting_confirmation: bool = False
    answers_read_back: bool = False  # the current customer turn is the answer to the read-back
    close_reason: CloseReason | None = None
    asked: FieldName | None = None  # the field being asked for when the turn began
    reasks: dict[FieldName, int] = {}  # unproductive turns per field
    customer_turns: int = 0
    call_cap_turns: int = 0  # consecutive
    last_off_topic_turn: int | None = None
    model_failures: int = 0  # consecutive turns without a working model

    @property
    def missing(self) -> list[FieldName]:
        return missing(self.draft)

    @property
    def closed(self) -> bool:
        return self.phase is Phase.CLOSED

    def attempts_left(self, field: FieldName) -> int:
        return max(0, self.caps.max_reasks_per_field - self.reasks.get(field, 0))

    @property
    def status(self) -> ConversationStatus:
        if self.close_reason is None:
            return ConversationStatus.IN_PROGRESS
        return _STATUS_BY_REASON[self.close_reason]

    @property
    def needs_read_back(self) -> bool:
        """All required fields are valid but the customer's next message would not be an answer
        to a read-back of this exact ticket: it changed, or something else was said since."""
        fresh = self.awaiting_confirmation or self.answers_read_back
        return self.phase is Phase.CONFIRMING and not (fresh and self.read_back == self.draft)

    @property
    def confirmed_by_reply(self) -> bool:
        """This turn is a plain yes to a read-back of the current ticket: code submits it without
        asking the model (which sometimes forgets `submit_ticket` on a bare "yes"). A short yes
        that names a value ("yes, the urgency is high") goes to the model first (TASK-031)."""
        return (
            self.phase is Phase.CONFIRMING
            and self.answers_read_back
            and self.read_back == self.draft
            and is_plain_yes(self.utterance)
            and not self._stated_fields()
        )

    @property
    def changed_since_read_back(self) -> list[FieldName]:
        """Fields whose value differs from the read-back being answered (none before one)."""
        if self.read_back is None:
            return []
        return [
            name
            for name in FieldName
            if getattr(self.read_back, name.value) != getattr(self.draft, name.value)
        ]

    @property
    def confirmed_by_yes(self) -> bool:
        """This turn's clear yes, of any length, answers a read-back that still stands for every
        required field: code submits it when the model's turn didn't (TASK-031; the hosted model
        often answers a longer yes in prose). Optional values added in the same message ("yes,
        and my email is …") are confirmed with it; a changed required field, or a refused value,
        needs a fresh read-back."""
        return (
            self.phase is Phase.CONFIRMING
            and self.answers_read_back
            and self.read_back is not None
            and not self._required_changed
            and is_clear_yes(self.utterance)
        )

    @property
    def _required_changed(self) -> bool:
        return any(SPECS_BY_NAME[name].required for name in self.changed_since_read_back)

    def read_back_given(self) -> "IntakeState":
        """The customer was just read this draft; a later clear yes confirms exactly it."""
        return self.model_copy(update={"read_back": self.draft, "awaiting_confirmation": True})

    def read_back_disputed(self) -> "IntakeState":
        """A bare no to the read-back: the customer is asked what to change, and their next
        message still answers the read-back (a correction is accepted), but a yes to that
        question confirms nothing until the ticket is read back again (TASK-074)."""
        return self.model_copy(update={"read_back": None, "awaiting_confirmation": True})

    def begin_turn(self, utterance: str, *, last_reply: str = "") -> "IntakeState":
        """A customer message arrived; the turn's tool calls are judged against it.

        The field asked for is the first missing one, or the urgency when the agent's last reply
        asked only for that (TASK-071: the model sometimes asks it before the description)."""
        missing_now = self.missing
        if FieldName.URGENCY in missing_now and asks_only_urgency(last_reply):
            asked = FieldName.URGENCY
        else:
            asked = missing_now[0] if missing_now else None
        return self.model_copy(
            update={
                "utterance": utterance,
                "heard": (*self.heard, utterance),
                "turn_results": (),
                "asked": asked,
                "answers_read_back": self.awaiting_confirmation,
                "awaiting_confirmation": False,
                "customer_turns": self.customer_turns + 1,
            }
        )

    def update(self, proposed: ProposedValues) -> tuple["IntakeState", list[FieldResult]]:
        """Proposed values go through the ticket domain (`apply` is the only writer of fields)."""
        self._require_open()
        draft, results = apply(
            self.draft, proposed, heard="\n".join(self.heard), answered=self._answered
        )
        rejected = disputes(results, draft)
        # A rejected value means the customer is still giving or correcting something: keep
        # collecting, and a read-back given earlier no longer stands (they disputed it).
        phase = Phase.CONFIRMING if not missing(draft) and not rejected else Phase.COLLECTING
        state = self.model_copy(
            update={
                "draft": draft,
                "phase": phase,
                "read_back": None if rejected else self.read_back,
                "turn_results": (*self.turn_results, *results),
            }
        )
        return state, results

    @property
    def urgency_in_own_words(self) -> bool:
        """This message answers the urgency question in the customer's own words, and no level is
        saved yet (TASK-063: the model is asked once for one). Only when urgency was the field
        being asked for: `_answered`'s category-and-urgency case is read after this turn's saves,
        so a description that leaves only those two missing would match it."""
        return self.asked is FieldName.URGENCY and FieldName.URGENCY in self._answered

    @property
    def _answered(self) -> frozenset[FieldName]:
        """The urgency, when this message answers the urgency question in the customer's own
        words ("I need it before my trip on Saturday"): the model's level is trusted, and the
        read-back asks the customer to confirm it (TASK-056). The urgency question is the next
        one once order number and description are in, unless the message is about the category.
        A short answer the synonym table reads as exactly one level keeps the table's level.
        At the read-back, a correction that talks about the urgency in the customer's own words
        ("it's not super urgent, the trip is next month") is trusted the same way (TASK-074): the
        new read-back asks them to confirm it. A message that only names a category is no urgency
        answer (TASK-075)."""
        if not gives_an_answer(self.utterance) or answered_urgency(self.utterance) is not None:
            # A short answer code reads as one level ("puede esperar", "muy alta"): code's
            # reading stands, a different level from the model is refused as before.
            return frozenset()
        if (
            self.answers_read_back
            and mentions_urgency(self.utterance)
            and not manipulates_urgency(self.utterance)
        ):
            return frozenset({FieldName.URGENCY})
        if FieldName.URGENCY not in self.missing:
            return frozenset()
        about_category = bool(category_mentions(phrase_key(self.utterance)))
        if about_category and not mentions_urgency(self.utterance):
            # A category given for the urgency question ("item danificado"): no urgency in it,
            # so the model's level would be a guess (TASK-075).
            return frozenset()
        asked = self.asked is FieldName.URGENCY or (
            self.missing == [FieldName.CATEGORY, FieldName.URGENCY] and not about_category
        )
        return frozenset({FieldName.URGENCY}) if asked else frozenset()

    def _stated_fields(self) -> dict[FieldName, str]:
        """Customer-stated fields to consider before saving or confirming this turn."""
        candidates = stated_values(self.utterance)
        if not self.answers_read_back:
            candidates = {
                field: value
                for field, value in candidates.items()
                if field in {FieldName.ORDER_NUMBER, FieldName.CUSTOMER_NAME}
                or (field == FieldName.CONTACT_EMAIL and self.draft.contact_email is None)
            }
        if self.draft.order_number is None and len(orders := prefixed_orders(self.utterance)) == 1:
            # Also inside a question ("¿dónde está mi pedido NG-343322?"; TASK-050).
            candidates.setdefault(FieldName.ORDER_NUMBER, orders.pop())
        if self.draft.category is None and (category := arrival_category(self.utterance)):
            candidates.setdefault(FieldName.CATEGORY, category)
        if (urgency := declared_urgency(self.utterance)) or (
            self.draft.urgency is None and (urgency := answered_urgency(self.utterance))
        ):
            candidates[FieldName.URGENCY] = urgency
        if (description := self._own_words_description()) is not None:
            candidates[FieldName.DESCRIPTION] = description
        if stated_category := declared_category(self.utterance):
            candidates[FieldName.CATEGORY] = stated_category
        elif self.draft.category in (None, Category.OTHER) and described_damage(self.utterance):
            candidates[FieldName.CATEGORY] = Category.DAMAGED_ITEM
        elif self.draft.category is None and (category := answered_category(self.utterance)):
            candidates[FieldName.CATEGORY] = category
        return candidates

    def _own_words_description(self) -> str | None:
        """The customer's message as the description, when the model described the problem from
        it in other words (refused: not the customer's words) and none is saved yet: "llegó con el
        pole roto" reworded as "el pole está roto" (TASK-075). Not a question, and only when the
        message itself passes the description check; the read-back shows it for confirmation."""
        said = set(phrase_key(self.utterance).split())
        reworded = any(
            r.field is FieldName.DESCRIPTION
            and not r.accepted
            and r.reason_code is ReasonCode.NOT_FROM_CUSTOMER
            # Reworded from this message, not from an earlier one: they share content words.
            and len(said & set(phrase_key(r.proposed).split()) - _SMALL_WORDS) >= 2
            for r in self.turn_results
        )
        if not reworded or self.draft.description is not None or "?" in self.utterance:
            return None
        try:
            return normalise_description(self.utterance)
        except InvalidFieldValueError:
            return None

    def _stated_changes(self) -> dict[FieldName, str]:
        """Stated values that differ from the draft and count as a change: another order number
        only as a correction ("actually it's NG-…") or when none is held, not a second order the
        customer mentions ("please also check NG-111111"; TASK-072)."""
        return {
            field: value
            for field, value in self._stated_fields().items()
            if (
                field != FieldName.ORDER_NUMBER
                or self.draft.order_number is None
                or corrects_order(self.utterance)
            )
            and getattr(self.draft, field.value) != value
        }

    def save_stated_values(self) -> tuple["IntakeState", list[FieldResult]]:
        """Recover unambiguous fields through the normal validator after the model's turn."""
        stated = {
            field: value
            for field, value in self._stated_changes().items()
            if not any(
                r.field == field and r.proposed == value and not r.accepted
                for r in self.turn_results
            )
        }
        if not stated or self.closed:
            return self, []
        return self.update(ProposedValues(**{f.value: v for f, v in stated.items()}))

    def submit(self) -> "IntakeState":
        """Close `complete`; refused unless every required field is valid and confirmed: read back
        unchanged (optional values may be added in the confirming message) and answered with a
        clear yes."""
        self._require_open()
        if self.missing:
            raise SubmitRefusedError(
                Refusal.FIELDS_MISSING,
                f"required fields still missing: {', '.join(self.missing)}",
            )
        if self.read_back is None:
            raise SubmitRefusedError(
                Refusal.NOT_READ_BACK,
                "the ticket has not been read back to the customer yet",
            )
        if self._stated_changes():
            raise SubmitRefusedError(
                Refusal.CHANGED_SINCE_READ_BACK, "Save the stated value before submitting."
            )
        if self._required_changed:  # an optional value added with the yes needs no read-back
            raise SubmitRefusedError(
                Refusal.CHANGED_SINCE_READ_BACK,
                "the ticket changed after the read-back: read it back again first",
            )
        if not self.answers_read_back:
            raise SubmitRefusedError(
                Refusal.NOT_READ_BACK,
                "the customer's last message does not answer the read-back: it must be read back "
                "again first",
            )
        if not is_clear_yes(self.utterance):
            raise SubmitRefusedError(
                Refusal.NO_CLEAR_YES,
                "the customer's last message is not a clear yes to the read-back",
            )
        return self._close(CloseReason.CONFIRMED)

    def end_turn(
        self,
        *,
        call_cap_hit: bool,
        model_failed: bool = False,
        model_busy: bool = False,
        answered_question: bool = False,
        answered_recall: bool = False,
    ) -> "IntakeState":
        """Settle the phase after the customer's turn; caps may close the conversation.

        `model_busy`: a hosted model refused the turn on its quota (rate limited). Not an outage,
        so it neither counts towards nor resets `model_failures`, and it isn't a re-ask.
        `answered_question`: the model answered a knowledge-base question this turn (PRD 004):
        unless a value was refused, the customer didn't fail to give the asked field.
        `answered_recall`: the customer answered code's "the same issue?" question (PRD 005): not
        a re-ask, even when the model tried to save the answer as a value and it was refused."""
        if self.closed:
            return self
        if model_busy:
            model_failures = self.model_failures
        else:
            model_failures = self.model_failures + 1 if model_failed else 0
        if model_failures >= self.caps.max_model_failures:
            return self.model_copy(update={"model_failures": model_failures})._close(
                CloseReason.MODEL_FAILURE
            )
        rejected = disputes(self.turn_results, self.draft)
        # Not the customer failing to give the asked field: the model was down or busy, or the
        # customer asked a question and got an answer (the turn cap still bounds a run of them).
        excused = (
            model_failed or model_busy or answered_recall or (answered_question and not rejected)
        )
        if not self.missing and not rejected:
            state = self.model_copy(update={"phase": Phase.CONFIRMING})
        elif excused:
            state = self
        else:
            state = self._count_reask()
        call_cap_turns = self.call_cap_turns + 1 if call_cap_hit else 0
        # The read-back has been answered, whatever the answer was, unless the model couldn't
        # process the answer (busy or down): the customer gets an apology, not a repeat of the
        # read-back, and their next message (the correction again, or a yes) answers it.
        unanswered = (model_busy or model_failed) and self.answers_read_back
        state = state.model_copy(
            update={
                "call_cap_turns": call_cap_turns,
                "model_failures": model_failures,
                "awaiting_confirmation": unanswered,
                "answers_read_back": False,
            }
        )
        if state.asked is not None and state.attempts_left(state.asked) == 0:
            return state._close(CloseReason.REASK_CAP)
        if call_cap_turns >= self.caps.max_call_cap_turns:
            return state._close(CloseReason.LLM_CALL_CAP)
        if state.customer_turns >= self.caps.max_customer_turns:
            return state._close(CloseReason.TURN_CAP)
        return state

    def _count_reask(self) -> "IntakeState":
        """A turn that accepted nothing and left the asked field missing is a re-ask."""
        progressed = any(r.accepted for r in self.turn_results)
        if self.asked is None or progressed or self.asked not in self.missing:
            return self
        reasks = {**self.reasks, self.asked: self.reasks.get(self.asked, 0) + 1}
        return self.model_copy(update={"reasks": reasks})

    def end(self, reason: EndReason) -> "IntakeState":
        """Close without a ticket: the customer left, lacks a required value, or is off-scope."""
        self._require_open()
        if reason is EndReason.CANNOT_PROVIDE and not self.missing:
            raise EndRefusedError(
                Refusal.NOTHING_MISSING,
                "every required field is valid: read the ticket back and ask to confirm instead",
            )
        return self._close(CloseReason(reason.value))

    def request_review(self) -> "IntakeState":
        self._require_open()
        return self._close(CloseReason.HUMAN_REVIEW)

    def input_ended(self) -> "IntakeState":
        """The channel closed (EOF, Ctrl-C): the customer is gone."""
        return self if self.closed else self._close(CloseReason.INPUT_ENDED)

    def _require_open(self) -> None:
        if self.closed:
            raise TransitionRefusedError(
                Refusal.ALREADY_CLOSED, f"the conversation is already closed ({self.close_reason})"
            )

    def _close(self, reason: CloseReason) -> "IntakeState":
        return self.model_copy(update={"phase": Phase.CLOSED, "close_reason": reason})


# Refusals that can't be the customer giving or correcting a value the ticket already holds: the
# model restated it emptier or vaguer ("artículo equivocado" after a full description; TASK-069).
RESTATEMENT_REASONS = frozenset({ReasonCode.EMPTY, ReasonCode.NOT_SPECIFIC})


def disputes(results: Iterable[FieldResult], draft: TicketDraft) -> bool:
    """A refused value that keeps the conversation collecting and voids a read-back: any refusal
    except a vaguer restatement of a field `draft` holds."""
    return any(
        not r.accepted
        and not (r.reason_code in RESTATEMENT_REASONS and getattr(draft, r.field.value) is not None)
        for r in results
    )
