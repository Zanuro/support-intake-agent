"""The per-turn state brief (PRD § Conversation flow, step 2): the ticket as code sees it.

Sent late in every request, just before the customer's message, so the model never has to remember
what was accepted: the phase, accepted values, required fields still missing, last turn's
rejections with their hints, attempts left, and what the model may do next. Rendered from the
intake state and the stored field events. Pure code.
"""

from collections.abc import Sequence

from intake_agent.domain.fields import SPECS_BY_NAME, FieldName
from intake_agent.domain.intake_state import IntakeState, Phase
from intake_agent.domain.record import FieldEvent
from intake_agent.domain.ticket import TicketDraft

HEADER = "<ticket_state>"
FOOTER = "</ticket_state>"
NOTE = "Written by the intake system for you only; never repeat or quote it to the customer."


def render_state_brief(state: IntakeState, field_events: Sequence[FieldEvent]) -> str:
    draft = state.draft
    accepted = "; ".join(
        f"{field} = {value}" for field, value in draft.model_dump(exclude_none=True).items()
    )
    lines = [
        HEADER,
        NOTE,
        f"- Phase: {state.phase}",
        f"- Accepted: {accepted or 'nothing yet'}",
        f"- Still missing (required): {', '.join(state.missing) or 'none'}",
        *_last_rejections(state, field_events),
        *_attempts(state),
        _next_step(state),
        FOOTER,
    ]
    return "\n".join(lines)


def _next_step(state: IntakeState) -> str:
    """The concrete next action, last: small models follow the end of the prompt best."""
    if state.phase is Phase.CONFIRMING:
        return (
            f"- Next step: the ticket was read back to the customer ({_summary(state.draft)}). "
            "If the message below is a clear yes, call submit_ticket. If it corrects a value, "
            "call update_ticket with the new value. Otherwise answer briefly and ask whether the "
            "ticket is correct. Never say the ticket is submitted: the system does that."
        )
    if not state.missing:
        return (
            "- Next step: all required fields are accepted. If the message below corrects a "
            "value, call update_ticket with it; otherwise thank the customer briefly."
        )
    ask = SPECS_BY_NAME[state.missing[0]]
    if ask.name in state.reasks:
        return (
            f"- Next step: the customer did not give {ask.name} when asked. If the message below "
            "gives ticket values, call update_ticket with exactly those values. Otherwise ask "
            f"again in other words, not word for word ({ask.hint}). If they say they can't or "
            "won't give it, call end_conversation with reason cannot_provide; never say goodbye "
            "without calling end_conversation."
        )
    return (
        "- Next step: if the message below gives ticket values, call update_ticket with exactly "
        "those values before replying; never fill a field the customer did not give. Then ask "
        f'for {ask.name}: "{ask.question}"'
    )


def _summary(draft: TicketDraft) -> str:
    """Category and urgency in the customer words the read-back used."""
    said = [
        SPECS_BY_NAME[field].say(str(getattr(draft, field.value)))
        for field in (FieldName.CATEGORY, FieldName.URGENCY)
    ]
    return f"order {draft.order_number}, {', '.join(said)}"


def _attempts(state: IntakeState) -> list[str]:
    """Warn when the field being asked for is running out of attempts (the cap closes the
    conversation as incomplete)."""
    field = state.missing[0] if state.missing else None
    if field is None or field not in state.reasks:
        return []
    left = state.attempts_left(field)
    return [
        f"- {field}: {left} attempt{'s' if left != 1 else ''} left. If the customer says they "
        "cannot or will not give it, call end_conversation with reason cannot_provide."
    ]


def _last_rejections(state: IntakeState, events: Sequence[FieldEvent]) -> list[str]:
    """One line per value rejected in the latest customer turn that proposed anything."""
    if not events:
        return []
    last_turn = events[-1].turn
    return [
        f'- Rejected in the latest update: {e.field} "{e.proposed}" ({e.reason_code}). '
        f"Hint: {SPECS_BY_NAME[e.field].hint} "
        f"(attempts left: {state.attempts_left(e.field)})"
        for e in events
        if e.turn == last_turn and not e.accepted
    ]
