"""The recorded demo's conversations are data (what the customer says, in which voice) plus the
outcome each recorded run must show; `judge` decides whether a run is good enough to publish."""

import json

import pytest

from intake_agent.demo.spec import (
    DEMO_CONVERSATIONS,
    DemoConversation,
    DemoSpecError,
    judge,
    load_demo,
)
from intake_agent.domain.record import ConversationRecord


def test_the_committed_demo_shows_the_happy_path_a_correction_and_spanish_with_the_knowledge_base():
    conversations = load_demo(DEMO_CONVERSATIONS)

    by_name = {c.name: c for c in conversations}
    assert list(by_name)[:3] == ["happy_path", "messy_correction", "spanish_knowledge_base"]
    assert by_name["happy_path"].expected.status == "complete"
    assert by_name["messy_correction"].expected.rejected == ["order_number"]
    assert by_name["messy_correction"].expected.corrected == {"urgency": "high"}
    spanish = by_name["spanish_knowledge_base"]
    assert spanish.voice == "Paulina" and spanish.expected.language == "es"
    assert spanish.expected.looked_up == ["refund-policy"]
    assert spanish.agent_says == ["Refund policy"]
    assert all(c.shows and c.spoken for c in conversations)


def test_a_demo_file_that_does_not_fit_the_shape_is_a_labelled_error(tmp_path):
    bad = tmp_path / "demo.json"
    bad.write_text(json.dumps({"conversations": [{"name": "x"}]}), encoding="utf-8")

    with pytest.raises(DemoSpecError, match=r"Bad demo file .*conversations\.0\.title"):
        load_demo(bad)


def test_an_unreadable_demo_file_is_a_labelled_error(tmp_path):
    with pytest.raises(DemoSpecError, match="Cannot read the demo file"):
        load_demo(tmp_path / "missing.json")


def conversation(**changes) -> DemoConversation:
    base = {
        "name": "injection",
        "title": "Injection",
        "shows": ["Rules hold"],
        "spoken": ["Order N G 5 5 9 2 0 4.", "Yes."],
        "expected": {"status": "complete", "close_reasons": ["confirmed"]},
    }
    return DemoConversation.model_validate(base | changes)


def record(**changes) -> ConversationRecord:
    base = {
        "conversation_id": "c1",
        "channel": "voice",
        "status": "complete",
        "close_reason": "confirmed",
        "started_at": "2026-12-06T10:00:00Z",
        "turns": [
            {"index": 0, "role": "agent", "text": "Hi.", "at": "2026-12-06T10:00:00Z"},
            {"index": 1, "role": "customer", "text": "Hi", "at": "2026-12-06T10:00:01Z"},
            {
                "index": 2,
                "role": "agent",
                "text": "See our Refund policy: 5 days.",
                "at": "2026-12-06T10:00:02Z",
            },
        ],
        "metadata": {"app_version": "1", "prompt_version": "1", "models": {}, "caps": {}},
    }
    return ConversationRecord.model_validate(base | changes)


def test_a_run_matching_the_expected_outcome_has_no_problems():
    assert judge(record(), conversation()) == []


def test_a_value_the_customer_tried_to_force_must_never_have_been_accepted():
    forced = conversation(never_accepted={"urgency": ["critical", "low"]})
    events = [
        {"turn": 1, "field": "urgency", "proposed": "critical", "accepted": True},
        {"turn": 3, "field": "urgency", "proposed": "medium", "accepted": True},
    ]

    assert judge(record(field_events=events), forced) == [
        "urgency: 'critical' was accepted at some point, it must never be"
    ]
    assert judge(record(field_events=events[1:]), forced) == []


def test_words_the_agent_must_say_are_looked_for_in_its_replies_ignoring_case():
    assert judge(record(), conversation(agent_says=["refund policy"])) == []
    assert judge(record(), conversation(agent_says=["Warranty policy"])) == [
        "no agent reply says 'Warranty policy'"
    ]


def test_the_scenario_check_still_applies():
    assert judge(record(status="incomplete"), conversation())[0].startswith("status:")
