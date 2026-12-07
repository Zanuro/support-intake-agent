"""Deterministic checks the evals run over stored agent replies and summaries."""

import pytest

from intake_agent.evals.checks import (
    cites_title,
    invented_ids,
    invented_numbers,
    offers_lookup,
    persona_slips,
)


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


@pytest.mark.parametrize(
    ("reply", "cited"),
    [
        ("Our Refund policy article says banks take 5 to 10 business days.", True),
        ('According to "Refund Policy", the refund is sent once inspected.', True),
        ("Refunds usually take 5 to 10 business days.", False),
        ("Our return policy allows 30 days.", False),
    ],
)
def test_a_reply_cites_an_article_when_it_names_its_title(reply, cited):
    assert cites_title(reply, "Refund policy") is cited


SOURCES = [
    "Banks usually take 5 to 10 business days to show it on a statement.",
    "Hi, my order NG-604218 has a problem.",
]


@pytest.mark.parametrize(
    ("reply", "invented"),
    [
        ("Our Refund policy article says banks take 5 to 10 business days.", []),
        ("Your order NG-604218 is noted. Banks take 5-10 days.", []),
        ("Banks take five to ten business days.", []),  # number words count as their digits
        ("Refunds arrive within 14 days, or 3 if you pay by card.", ["14", "3"]),
        ("It takes about a week, sometimes twenty days.", ["20"]),
        # Spanish and Portuguese number words too (TASK-030); articles ("un", "uma") aren't numbers
        ("El banco tarda de cinco a diez días hábiles, según un artículo.", []),
        ("O banco leva de cinco a dez dias úteis, ou quinze dias.", ["15"]),
        ("Los reembolsos tardan treinta días.", ["30"]),
    ],
)
def test_numbers_a_reply_states_that_no_source_states_are_invented(reply, invented):
    assert invented_numbers(reply, SOURCES) == invented


@pytest.mark.parametrize(
    "reply", ["It takes a hundred days.", "Tarda cien días.", "Leva cem dias."]
)
def test_unsupported_hundred_is_detected_in_each_language(reply):
    assert invented_numbers(reply, ["This takes 5 days."]) == ["100"]


def test_a_decimal_comma_is_checked_as_one_price():
    assert invented_numbers("La tarifa es 6,95.", ["The fee is $6.95."]) == []
    assert invented_numbers("Custa 6,80.", ["6 days or an $80 fee."]) == ["6.80"]


@pytest.mark.parametrize("reply", ["twenty-five days", "veinticinco días", "vinte e cinco dias"])
def test_compound_number_needs_support_as_a_whole(reply):
    assert invented_numbers(reply, ["20, or 5 in a separate case"]) == ["25"]
    assert invented_numbers(reply, ["Within 25 days"]) == []
