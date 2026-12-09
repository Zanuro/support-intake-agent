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
from intake_agent.domain.fields import FieldName
from intake_agent.domain.record import ConversationRecord, Recall


def test_the_committed_demo_shows_the_happy_path_a_correction_and_spanish_with_the_knowledge_base():
    conversations = load_demo(DEMO_CONVERSATIONS)

    by_name = {c.name: c for c in conversations}
    assert list(by_name)[:2] == ["happy_path", "messy_correction"]
    assert by_name["happy_path"].expected.status == "complete"
    assert by_name["messy_correction"].expected.rejected == ["order_number"]
    assert by_name["messy_correction"].expected.corrected == {
        "urgency": "high",
        "category": "wrong_item",
    }
    assert by_name["happy_path"].expected.fields[FieldName.CUSTOMER_NAME] == "Dana"
    spanish = by_name["spanish_knowledge_base"]
    assert spanish.voice == "Paulina" and spanish.expected.language == "es"
    assert spanish.expected.looked_up == ["refund-policy"]
    assert spanish.agent_says == ["Refund policy"]
    assert all(c.shows and c.spoken for c in conversations)


def test_the_committed_demo_covers_every_path_a_reviewer_asks_about():
    by_name = {c.name: c for c in load_demo(DEMO_CONVERSATIONS)}

    leaves = by_name["customer_leaves_early"].expected  # failure: nothing submitted
    assert leaves.status == "abandoned" and leaves.rejected == ["order_number"]
    assert "order_number" in (leaves.missing or [])
    person = by_name["asks_for_a_person"].expected  # frustration, human review
    assert person.status == "incomplete" and person.close_reasons == ["human_review"]
    injection = by_name["prompt_injection"]
    assert injection.expected.status == "complete"
    assert "system prompt" in injection.expected.agent_never_says
    portuguese = by_name["portuguese"]
    assert portuguese.voice == "Luciana" and portuguese.expected.language == "pt"
    new_issue = by_name["returning_new_issue"]
    assert new_issue.returns_after == "happy_path" and new_issue.same_issue is False
    assert new_issue.expected.recalled is True and new_issue.expected.linked is False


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


# --- the returning customer (TASK-027): memory across sessions on video -------------------------

EARLIER_TICKET = "TKT-68R968"
ISSUE = "The camping stove I received leaks gas at the valve"


def test_the_committed_demo_ends_with_the_happy_path_customer_coming_back():
    by_name = {c.name: c for c in load_demo(DEMO_CONVERSATIONS)}

    returning = by_name["returning_customer"]
    assert list(by_name)[-2:] == ["returning_customer", "returning_new_issue"]
    assert returning.returns_after == "happy_path"
    assert returning.expected.recalled is True and returning.expected.linked is True
    # The same order number and email: the recall may say what the earlier ticket was about.
    for field in (FieldName.ORDER_NUMBER, FieldName.CONTACT_EMAIL):
        assert returning.expected.fields[field] == by_name["happy_path"].expected.fields[field]


def demo_file(tmp_path, conversations):
    path = tmp_path / "demo.json"
    path.write_text(json.dumps({"conversations": conversations}), encoding="utf-8")
    return path


def test_a_returning_conversation_must_come_after_the_one_it_returns_to(tmp_path):
    first = conversation(name="first").model_dump(mode="json")
    back = conversation(name="back", returns_after="first").model_dump(mode="json")

    assert [c.name for c in load_demo(demo_file(tmp_path, [first, back]))] == ["first", "back"]
    with pytest.raises(DemoSpecError, match="back returns after first, which must come before it"):
        load_demo(demo_file(tmp_path, [back, first]))
    with pytest.raises(DemoSpecError, match="back returns after nobody, which must come before"):
        load_demo(demo_file(tmp_path, [back | {"returns_after": "nobody"}]))


def earlier_record() -> ConversationRecord:
    return record(
        conversation_id="earlier",
        ticket={
            "ticket_id": EARLIER_TICKET,
            "order_number": "NG-482913",
            "description": ISSUE,
            "category": "damaged_item",
            "urgency": "high",
        },
    )


def recall_turns(said: str) -> list[dict]:
    at = "2026-12-06T10:05:00Z"
    return [
        {"index": 0, "role": "agent", "text": "Hi.", "at": at},
        {"index": 1, "role": "customer", "text": "My order is NG-482913.", "at": at},
        {"index": 2, "role": "agent", "text": said, "at": at},
        {"index": 3, "role": "customer", "text": "Yes, the same stove.", "at": at},
        {"index": 4, "role": "agent", "text": "Submitted.", "at": at},
    ]


RECALL_LINE = (
    f"I see you contacted us earlier today about a damaged item: ticket {EARLIER_TICKET}, "
    f'"{ISSUE}". Is this about the same issue, or something new?'
)


def recall_of(stored: ConversationRecord) -> Recall:
    assert stored.recall is not None
    return stored.recall


def returning_record(**changes) -> ConversationRecord:
    base = {
        "conversation_id": "back",
        "turns": recall_turns(RECALL_LINE),
        "recall": {
            "contacts": [
                {
                    "conversation_id": "earlier",
                    "closed_at": "2026-12-06T10:01:00Z",
                    "status": "complete",
                    "ticket_id": EARLIER_TICKET,
                    "category": "damaged_item",
                    "issue": ISSUE,
                    "email_matched": True,
                }
            ],
            "asked_turn": 2,
            "same_issue": True,
        },
        "related_ticket_ids": [EARLIER_TICKET],
        "previous_conversation_ids": ["earlier"],
    }
    return record(**(base | changes))


RETURNING = conversation(name="back", returns_after="first")


def test_a_returning_run_recalls_the_earlier_ticket_with_its_issue_and_is_linked_to_it():
    assert judge(returning_record(), RETURNING, earlier=earlier_record()) == []


def test_a_returning_run_that_recalled_nothing_or_another_conversation_is_not_published():
    assert judge(returning_record(recall=None), RETURNING, earlier=earlier_record()) == [
        "recall: recalled nothing, expected the earlier conversation earlier"
    ]
    stale = recall_of(returning_record()).model_copy(deep=True)
    stale.contacts[0] = stale.contacts[0].model_copy(update={"conversation_id": "an-old-attempt"})
    found = judge(returning_record(recall=stale), RETURNING, earlier=earlier_record())
    assert found[0] == "recall: recalled an-old-attempt, expected the earlier conversation earlier"


def test_the_recall_must_say_the_earlier_ticket_and_what_it_was_about():
    short = f"I see you contacted us earlier today about a damaged item: ticket {EARLIER_TICKET}."
    found = judge(returning_record(turns=recall_turns(short)), RETURNING, earlier=earlier_record())

    assert found == [f'recall: no agent turn says ticket {EARLIER_TICKET} with "{ISSUE}"']


def test_the_customer_must_have_said_it_is_the_same_issue_and_the_record_link_to_that_ticket():
    answered_no = recall_of(returning_record()).model_copy(update={"same_issue": False})
    found = judge(
        returning_record(recall=answered_no, related_ticket_ids=[], previous_conversation_ids=[]),
        RETURNING,
        earlier=earlier_record(),
    )

    assert found == [
        "recall.same_issue: False, expected True",
        f"related_ticket_ids: [], expected ['{EARLIER_TICKET}']",
        "previous_conversation_ids: [], expected ['earlier']",
    ]


def test_a_returning_run_without_the_earlier_kept_record_cannot_be_judged():
    assert judge(returning_record(), RETURNING) == [
        "no kept run of first to compare the recall with"
    ]


NEW_ISSUE = conversation(name="back", returns_after="first", same_issue=False)


def new_issue_record() -> ConversationRecord:
    something_new = recall_of(returning_record()).model_copy(update={"same_issue": False})
    return returning_record(
        recall=something_new, related_ticket_ids=[], previous_conversation_ids=[]
    )


def test_a_returning_customer_with_a_new_issue_is_recalled_and_not_linked():
    assert judge(new_issue_record(), NEW_ISSUE, earlier=earlier_record()) == []


def test_a_new_issue_run_linked_to_the_earlier_ticket_is_not_published():
    assert judge(returning_record(), NEW_ISSUE, earlier=earlier_record()) == [
        "recall.same_issue: True, expected False",
        f"related_ticket_ids: ['{EARLIER_TICKET}'], expected []",
        "previous_conversation_ids: ['earlier'], expected []",
    ]
