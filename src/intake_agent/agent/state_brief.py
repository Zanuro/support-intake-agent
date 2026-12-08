"""The per-turn state brief (PRD § Conversation flow, step 2): the ticket as code sees it.

Sent late in every request, just before the customer's message, so the model never has to remember
what was accepted: the phase, accepted values, required fields still missing, last turn's
rejections with their hints, attempts left, and what the model may do next. Rendered from the
intake state and the stored field events. Pure code.
"""

from collections.abc import Sequence

from intake_agent.agent.messages import field_words, say_value
from intake_agent.domain.fields import SPECS_BY_NAME, FieldName
from intake_agent.domain.intake_state import IntakeState, Phase
from intake_agent.domain.language import DEFAULT_LANGUAGE, LANGUAGE_NAMES, supported
from intake_agent.domain.record import FieldEvent, Recall
from intake_agent.domain.ticket import TicketDraft

HEADER = "<ticket_state>"
MAX_CONTACTS_IN_BRIEF = 3
FOOTER = "</ticket_state>"
NOTE = "Written by the intake system for you only; never repeat or quote it to the customer."

# Measured on qwen3:8b (TASK-019): from a message giving the problem, category and urgency together
# it sometimes saved only category and urgency. Naming the description fixed that; the wording
# "next to the other values" keeps it from swallowing an order number into the description.
DESCRIPTION_HINT = (
    " If it also says what went wrong (an item and a problem), pass that as description too, in "
    "the customer's own words, next to the other values."
)


def render_state_brief(
    state: IntakeState,
    field_events: Sequence[FieldEvent],
    language: str = DEFAULT_LANGUAGE,
    recall: Recall | None = None,
) -> str:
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
        *_reply_language(language),
        *_previous_contacts(recall),
        _next_step(state, language),
        FOOTER,
    ]
    return "\n".join(lines)


# The fixed lines' form of address, so the model's replies don't switch between tú and usted
# (TASK-050).
_FORM_OF_ADDRESS = {"es": "; address the customer as usted", "pt": "; address the customer as você"}


def _reply_language(language: str) -> list[str]:
    """The language the conversation is in (decided by code each turn, PRD 003).

    Only for Spanish and Portuguese: in English the brief stays as the PRD scenarios were measured
    on (an always-present line lowered several_fields_first_turn from 3/3 to 1/3 on qwen3:8b).
    """
    chosen = supported(language) or DEFAULT_LANGUAGE
    if chosen is DEFAULT_LANGUAGE:
        return []
    name = LANGUAGE_NAMES[chosen]
    address = _FORM_OF_ADDRESS.get(chosen.value, "")
    return [
        f"- Reply language: {name}. The customer writes in {name}: write your reply in {name}"
        f"{address}. Plain text only, no Markdown. "
        "Infer category from a clear local-language description of the problem. "
        "Pass category and urgency as the allowed value that fits (the customer's words are "
        "accepted too) and the "
        "description in the customer's own words, never translated. The help articles are in "
        "English: write search_knowledge_base queries in English, then answer in "
        f"{name}."
    ]


_ANSWERS = {
    True: " The customer said this is the same issue.",
    False: " The customer said this is a new issue.",
    None: "",
}


def _previous_contacts(recall: Recall | None) -> list[str]:
    """Earlier contacts memory recalled (PRD 005); only when there are some, so a conversation
    without one sees the brief it always did."""
    if recall is None or not recall.contacts:
        return []
    contacts = "; ".join(
        f"{c.closed_at.date().isoformat()}: ticket {c.ticket_id or 'none'}, "
        f"{c.category or 'no category'}, {c.urgency or 'no urgency'}, {c.status}"
        + (f', "{c.issue}"' if c.issue and c.email_matched else "")  # TASK-024
        for c in recall.contacts[:MAX_CONTACTS_IN_BRIEF]
    )
    return [
        f"- Previous contacts of this customer, found by the order number or email they gave and "
        f"already mentioned to them by the system: {contacts}.{_ANSWERS[recall.same_issue]} "
        "Mention them only if the customer asks; they are not values for this ticket."
    ]


def _next_step(state: IntakeState, language: str) -> str:
    """The concrete next action, last: small models follow the end of the prompt best."""
    if state.phase is Phase.CONFIRMING:
        return (
            "- Next step: the ticket was read back to the customer "
            f"({_summary(state.draft, language)}). "
            "If the message below is a clear yes, call submit_ticket. If it corrects a value, "
            "call update_ticket with the new value. If it asks a general question (shipping, "
            "returns, refunds, warranty...), it is not a yes: call search_knowledge_base and "
            "answer from it. Otherwise answer briefly and ask whether the ticket is correct. "
            "Never say the ticket is submitted: the system does that."
        )
    if not state.missing:
        return (
            "- Next step: all required fields are accepted. If the message below corrects a "
            "value, call update_ticket with it; otherwise thank the customer briefly."
        )
    ask = SPECS_BY_NAME[state.missing[0]]
    hint = DESCRIPTION_HINT if FieldName.DESCRIPTION in state.missing else ""
    if ask.name in state.reasks:
        return (
            f"- Next step: the customer did not give {ask.name} when asked. If the message below "
            f"gives ticket values, call update_ticket with exactly those values.{hint} Otherwise "
            f"ask again in other words, not word for word ({ask.hint}). If they say they can't or "
            "won't give it, call end_conversation with reason cannot_provide; never say goodbye "
            "without calling end_conversation."
        )
    return (
        "- Next step: if the message below gives ticket values, call update_ticket with exactly "
        f"those values before replying; never fill a field the customer did not give.{hint} Then "
        f'ask for {ask.name}: "{field_words(ask.name, language).question}"'
    )


def _summary(draft: TicketDraft, language: str) -> str:
    """Category and urgency in the customer words the read-back used."""
    said = [
        say_value(field, str(getattr(draft, field.value)), language)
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
