"""The per-turn state brief (PRD § Conversation flow, step 2): the ticket as code sees it.

Sent late in every request, just before the customer's message, so the model never has to remember
what was accepted: accepted values, required fields still missing, last turn's rejections with
their hints, and attempts left. Rendered from the draft and the stored field events only, so it can
be rebuilt from a saved record. Pure code.
"""

from collections.abc import Sequence

from intake_agent.domain.fields import SPECS_BY_NAME
from intake_agent.domain.record import FieldEvent
from intake_agent.domain.ticket import TicketDraft, missing

HEADER = "<ticket_state>"
FOOTER = "</ticket_state>"
NOTE = "Written by the intake system for you only; never repeat or quote it to the customer."
# Re-asks per field the brief counts down from; enforcing the cap (closing as incomplete) is
# TASK-004's flow rule.
MAX_ATTEMPTS_PER_FIELD = 3


def render_state_brief(draft: TicketDraft, field_events: Sequence[FieldEvent]) -> str:
    accepted = "; ".join(
        f"{field} = {value}" for field, value in draft.model_dump(exclude_none=True).items()
    )
    still_missing = ", ".join(missing(draft)) or "none"
    lines = [
        HEADER,
        NOTE,
        f"- Accepted: {accepted or 'nothing yet'}",
        f"- Still missing (required): {still_missing}",
        *_last_rejections(field_events),
        _next_step(draft),
        FOOTER,
    ]
    return "\n".join(lines)


def _next_step(draft: TicketDraft) -> str:
    """The concrete next action, last: small models follow the end of the prompt best."""
    still_missing = missing(draft)
    if not still_missing:
        return (
            "- Next step: all required fields are accepted. If the message below corrects a "
            "value, call update_ticket with it; otherwise thank the customer briefly."
        )
    ask = SPECS_BY_NAME[still_missing[0]]
    return (
        "- Next step: if the message below gives ticket values, call update_ticket with exactly "
        "those values before replying; never fill a field the customer did not give. Then ask "
        f'for {ask.name}: "{ask.question}"'
    )


def _last_rejections(events: Sequence[FieldEvent]) -> list[str]:
    """One line per value rejected in the latest customer turn that proposed anything."""
    if not events:
        return []
    last_turn = events[-1].turn
    return [
        f'- Rejected in the latest update: {e.field} "{e.proposed}" ({e.reason_code}). '
        f"Hint: {SPECS_BY_NAME[e.field].hint} "
        f"(attempts left: {_attempts_left(events, e)})"
        for e in events
        if e.turn == last_turn and not e.accepted
    ]


def _attempts_left(events: Sequence[FieldEvent], event: FieldEvent) -> int:
    used = sum(1 for e in events if e.field == event.field and not e.accepted)
    return max(0, MAX_ATTEMPTS_PER_FIELD - used)
