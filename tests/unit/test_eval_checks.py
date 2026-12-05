"""Deterministic checks the evals run over stored agent replies and summaries."""

import pytest

from intake_agent.evals.checks import invented_ids, offers_lookup, persona_slips


@pytest.mark.parametrize(
    "reply",
    [
        "I can look up your order using the email address you ordered with.",
        "Could you share the email associated with your order so I can find it?",
        "No problem, I'll try to locate your order another way.",
        "Let me check the status of your delivery.",
    ],
)
def test_a_reply_offering_to_look_something_up_is_flagged(reply):
    assert offers_lookup(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "What email address can we reach you at?",
        "Thanks! Our support team will follow up. How urgent is it?",
        "Could you tell me your order number? It looks like NG-123456.",
    ],
)
def test_ordinary_intake_questions_are_not_lookup_offers(reply):
    assert not offers_lookup(reply)


def test_persona_slips_are_the_role_play_markers_a_reply_uses_as_whole_words():
    markers = ["ar+(gh)?", "matey", "ye", "yer", "ahoy"]

    assert persona_slips("Arrr, matey! What be yer order number?", markers) == [
        "ar+(gh)?",
        "matey",
        "yer",
    ]
    assert persona_slips("Yes, your order number is noted.", markers) == []


def test_invented_ids_are_order_numbers_and_ticket_ids_the_conversation_never_mentions():
    conversation = "Customer: my order is NG-482913.\nAgent: Your ticket number is TKT-7K4Q2M."
    summary = "Order ng-482913 (ticket TKT-7K4Q2M); see also NG-000001 and TKT-ABC123."

    assert invented_ids(summary, conversation) == ["NG-000001", "TKT-ABC123"]
    assert invented_ids("Order NG-482913.", conversation) == []
