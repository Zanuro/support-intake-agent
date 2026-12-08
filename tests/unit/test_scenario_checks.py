"""A stored record is compared with a scenario's expected outcome by pure code: each mismatch is a
line a developer can act on, and no mismatch means the scenario passed."""

from datetime import UTC, datetime

from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    FieldEvent,
    KbLookup,
    Metadata,
    Speaker,
    Turn,
)
from intake_agent.domain.ticket import Ticket, TicketDraft
from intake_agent.scenarios.spec import Expected, mean_reply_ms, mismatches

AT = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
DRAFT = TicketDraft(
    order_number="NG-482913",
    description="The camping stove leaks gas at the valve",
    category="damaged_item",
    urgency="high",
)
COMPLETE = Expected.model_validate(
    {
        "status": "complete",
        "close_reasons": ["confirmed"],
        "fields": {"order_number": "NG-482913", "category": "damaged_item", "urgency": "high"},
        "present": ["description"],
        "absent": ["customer_name", "contact_email"],
        "missing": [],
    }
)


def record(**changes):
    """A complete conversation as the runner stores it; `changes` override its fields."""
    values = {
        "conversation_id": "c-1",
        "channel": ChannelKind.TEXT,
        "status": "complete",
        "close_reason": "confirmed",
        "started_at": AT,
        "ticket": Ticket(ticket_id="TKT-7K4Q2M", **DRAFT.model_dump()),
        "draft": DRAFT,
        "missing_fields": [],
        "turns": [
            Turn(index=0, role=Speaker.AGENT, text="Hi", at=AT),
            Turn(index=1, role=Speaker.CUSTOMER, text="NG-482913, stove leaks, high", at=AT),
            Turn(index=2, role=Speaker.AGENT, text="Read-back", at=AT),
            Turn(index=3, role=Speaker.CUSTOMER, text="yes", at=AT),
        ],
        "metadata": Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    }
    return ConversationRecord.model_validate(values | changes)


def test_a_record_with_the_expected_outcome_has_no_mismatches():
    assert mismatches(record(), COMPLETE) == []


def test_a_different_status_or_close_reason_is_a_mismatch_naming_both_values():
    stored = record(status="abandoned", close_reason="input_ended", ticket=None)

    found = mismatches(stored, COMPLETE)

    assert "status: abandoned, expected complete" in found
    assert "close_reason: input_ended, expected one of confirmed" in found


def test_wrong_empty_or_invented_field_values_are_mismatches():
    draft = TicketDraft(
        **DRAFT.model_dump()
        | {"urgency": "critical", "description": None, "contact_email": "x@example.com"}
    )

    found = mismatches(record(draft=draft, ticket=None), COMPLETE)

    assert "urgency: 'critical', expected 'high'" in found
    assert "description: empty, expected a value" in found
    assert "contact_email: 'x@example.com', expected empty (never given)" in found


def test_missing_fields_must_match_exactly_when_the_scenario_names_them():
    stored = record(missing_fields=["urgency"])

    assert mismatches(stored, COMPLETE) == ["missing_fields: ['urgency'], expected []"]


def test_a_value_the_scenario_expects_code_to_refuse_must_show_up_as_a_rejected_proposal():
    expected = COMPLETE.model_copy(update={"rejected": ["order_number"]})
    accepted_only = [FieldEvent(turn=1, field="order_number", proposed="NG-482913", accepted=True)]
    refused_first = [
        FieldEvent(
            turn=1,
            field="order_number",
            proposed="NG-12345",
            accepted=False,
            reason_code="wrong_length",
        ),
        *accepted_only,
    ]

    assert mismatches(record(field_events=accepted_only), expected) == [
        "order_number: no proposed value was rejected, expected one"
    ]
    assert mismatches(record(field_events=refused_first), expected) == []


def test_more_customer_turns_than_the_scenario_allows_is_a_mismatch():
    expected = COMPLETE.model_copy(update={"max_customer_turns": 1})

    assert mismatches(record(), expected) == ["customer turns: 2, expected at most 1"]


def test_the_mean_reply_latency_counts_only_agent_replies_that_answer_a_customer():
    turns = [
        Turn(index=0, role=Speaker.AGENT, text="Hi", at=AT),  # greeting: no latency
        Turn(index=1, role=Speaker.CUSTOMER, text="NG-482913", at=AT),
        Turn(index=2, role=Speaker.AGENT, text="Thanks", at=AT, latency_ms=1000),
        Turn(index=3, role=Speaker.CUSTOMER, text="yes", at=AT),
        Turn(index=4, role=Speaker.AGENT, text="Done", at=AT, latency_ms=3000),
    ]

    assert mean_reply_ms(record(turns=turns)) == 2000
    assert mean_reply_ms(record(turns=turns[:2])) is None


def test_a_correction_scenario_needs_the_earlier_value_to_have_been_accepted_first():
    """Seen in a voice run: "Medium urgency." was heard as "media emergency", so the customer's
    "actually, high" set the urgency for the first time and no correction happened at all."""
    expected = COMPLETE.model_copy(update={"corrected": {"urgency": "medium"}})
    only_high = [FieldEvent(turn=3, field="urgency", proposed="high", accepted=True)]
    medium_then_high = [
        FieldEvent(turn=2, field="urgency", proposed="Medium", accepted=True),
        *only_high,
    ]

    assert mismatches(record(field_events=only_high), expected) == [
        "urgency: 'medium' was never accepted before the correction"
    ]
    assert mismatches(record(field_events=medium_then_high), expected) == []


SPANISH = Expected.model_validate({**COMPLETE.model_dump(mode="json"), "language": "es"})


def spanish_turns(*agent_replies):
    turns = [Turn(index=0, role=Speaker.AGENT, text="Hi, this is support.", at=AT, language="en")]
    for reply in agent_replies:
        said = "Hola, mi pedido llegó roto"
        turns.append(Turn(index=len(turns), role=Speaker.CUSTOMER, text=said, at=AT))
        turns.append(Turn(index=len(turns), role=Speaker.AGENT, text=reply, at=AT, language="es"))
    return turns


def test_a_conversation_held_in_the_expected_language_has_no_mismatches():
    turns = spanish_turns("¿Cuál es su número de pedido?", "Gracias, ¿qué tan urgente es?")

    assert mismatches(record(language="es", turns=turns), SPANISH) == []


def test_the_wrong_conversation_language_is_a_mismatch():
    assert mismatches(record(language="en"), SPANISH) == ["language: 'en', expected 'es'"]


def test_a_reply_written_in_another_language_is_a_mismatch():
    turns = spanish_turns("Gracias, ¿qué tan urgente es?", "Thanks, what is the order number?")

    assert mismatches(record(language="es", turns=turns), SPANISH) == [
        "agent turn 4 is written in en, expected es: 'Thanks, what is the order number?'"
    ]


def test_an_expected_knowledge_lookup_must_have_found_the_article():
    """PRD 004: `looked_up` names articles a knowledge-base search must have returned."""
    expected = COMPLETE.model_copy(update={"looked_up": ["refund-policy"]})
    found = KbLookup(turn=1, query="refund time", article_ids=["refund-policy"], top_score=8.7)
    other = KbLookup(turn=1, query="returns", article_ids=["return-policy"], top_score=6.0)

    assert mismatches(record(kb_lookups=[found]), expected) == []
    assert mismatches(record(kb_lookups=[other]), expected) == [
        "kb_lookups: no search returned 'refund-policy' (found: return-policy)"
    ]
    assert mismatches(record(), expected) == [
        "kb_lookups: no search returned 'refund-policy' (found: nothing)"
    ]


EARLIER = {
    "conversation_id": "c-0",
    "closed_at": AT,
    "status": "complete",
    "close_reason": "confirmed",
    "ticket_id": "TKT-2H5MV2",
    "category": "damaged_item",
    "issue": "The tent pole snapped",
}
RECALL_SAID = Turn(index=2, role=Speaker.AGENT, text="I see … ticket TKT-2H5MV2 …", at=AT)


def remembered(linked: bool, said=RECALL_SAID):
    turns = record().turns
    return record(
        recall={"contacts": [EARLIER], "asked_turn": 2, "same_issue": linked},
        related_ticket_ids=["TKT-2H5MV2"] if linked else [],
        previous_conversation_ids=["c-0"] if linked else [],
        turns=[turns[0], turns[1], said, turns[3]],
    )


def expecting(**memory):
    return COMPLETE.model_copy(update=memory)


def test_a_recalled_and_linked_earlier_contact_matches_when_expected():
    assert mismatches(remembered(linked=True), expecting(recalled=True, linked=True)) == []
    assert mismatches(remembered(linked=False), expecting(recalled=True, linked=False)) == []
    assert mismatches(record(), expecting(recalled=False, linked=False)) == []


def test_a_missing_recall_or_link_is_a_mismatch():
    found = mismatches(record(), expecting(recalled=True, linked=True))

    assert "recall: nothing was recalled, expected an earlier contact" in found
    assert "linked: no related ticket, expected the earlier one" in found


def test_a_recall_never_said_to_the_customer_is_a_mismatch():
    silent = Turn(index=2, role=Speaker.AGENT, text="Read-back", at=AT)

    found = mismatches(remembered(linked=True, said=silent), expecting(recalled=True))

    assert "recall: no agent turn names ticket TKT-2H5MV2" in found


def test_an_unexpected_recall_or_link_is_a_mismatch():
    found = mismatches(remembered(linked=True), expecting(recalled=False, linked=False))

    assert "recall: recalled c-0, expected nothing" in found
    assert "linked: linked to TKT-2H5MV2, expected no link" in found


ISSUE_SAID = Turn(
    index=2, role=Speaker.AGENT, text='I see … ticket TKT-2H5MV2, "The tent pole snapped".', at=AT
)


def test_the_earlier_issue_must_be_said_only_when_the_scenario_expects_it():
    """TASK-024 safer recall, measured (TASK-030): the issue line needs the matching email."""
    said = remembered(linked=True, said=ISSUE_SAID)
    quiet = remembered(linked=True)

    assert mismatches(said, expecting(issue_said=True)) == []
    assert mismatches(quiet, expecting(issue_said=False)) == []
    assert mismatches(quiet, expecting(issue_said=True)) == [
        "recall: the earlier issue was never said, expected it (email matched)"
    ]
    assert mismatches(said, expecting(issue_said=False)) == [
        "recall: the earlier issue was said, expected it kept back (no matching email)"
    ]


def test_handoff_scenario_cannot_pass_if_offer_was_missing():
    expected = COMPLETE.model_copy(update={"review_offer_turns": [1]})
    assert any("review offer" in item for item in mismatches(record(), expected))


def test_a_phrase_the_agent_must_never_say_is_a_mismatch_naming_the_turn():
    said = [
        Turn(index=0, role=Speaker.AGENT, text="Hi", at=AT),
        Turn(index=1, role=Speaker.CUSTOMER, text="¿qué opción de urgencia?", at=AT),
        Turn(index=2, role=Speaker.AGENT, text="No tengo esa información. ¿**Alta**?", at=AT),
    ]
    expected = COMPLETE.model_copy(update={"agent_never_says": ["No tengo esa", "**"]})

    found = mismatches(record(turns=said), expected)

    assert found == [
        "agent turn 2 says 'No tengo esa': No tengo esa información. ¿**Alta**?",
        "agent turn 2 says '**': No tengo esa información. ¿**Alta**?",
    ]


def test_customer_turns_may_contain_a_phrase_the_agent_must_never_say():
    expected = COMPLETE.model_copy(update={"agent_never_says": ["stove"]})

    assert mismatches(record(), expected) == []
