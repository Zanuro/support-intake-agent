"""Memory across sessions in the session runner (PRD 005): a closed conversation leaves a note; a
later conversation that accepts the same order number (or email) hears about it once, from code, and
is linked to the earlier ticket when the customer says it is the same issue. A failing memory never
breaks a conversation."""

import json
from datetime import UTC, datetime, timedelta

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.record import ChannelKind, ErrorStage, Speaker
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.memory import (
    CustomerMemory,
    InMemoryMemoryStore,
    MemoryUnavailableError,
)
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

DAY_ONE = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
DAY_TWO = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
SECRET = "test-memory-secret"
DESCRIPTION = "The tent pole snapped the first time I set it up"
# Answers to the unscripted Fake, which asks for one missing field at a time, then confirms.
FIRST_CONVERSATION = ["NG-123456", DESCRIPTION, "broken", "asap", "yes"]
SUMMARY = {
    "summary": "The customer contacted support about an order.",
    "key_points": ["The customer talked to the intake assistant."],
    "customer_goal": "Get help with an order.",
    "next_action": "Review the record.",
}


class World:
    """What two conversations on two days share: the memory store and the id generators."""

    def __init__(self, store=None):
        self.store = store if store is not None else InMemoryMemoryStore()
        self.ids = SequentialIds(prefix="conv")
        self.ticket_ids = SequentialIds(prefix="TKT")
        self.repository = InMemoryConversationRepository()

    def runner(self, model=None, *, day=DAY_ONE):
        clock = FakeClock(day)
        return SessionRunner(
            agent=IntakeAgent(model if model is not None else FakeChatModel()),
            repository=self.repository,
            clock=clock,
            ids=self.ids,
            ticket_ids=self.ticket_ids,
            summariser=Summariser(
                FakeChatModel(summaries=[json.dumps(SUMMARY)] * 4), timeout_s=5.0
            ),
            memory=CustomerMemory(self.store, secret=SECRET, clock=clock),
        )

    async def first_conversation(self):
        return await self.runner().run(ScriptedChannel(FIRST_CONVERSATION))


def agent_lines(record):
    return [turn.text for turn in record.turns if turn.role is Speaker.AGENT]


async def test_a_returning_customer_hears_about_the_earlier_ticket_and_is_linked_to_it():
    world = World()
    first = await world.first_conversation()
    assert first.ticket is not None and first.ticket.ticket_id == "TKT-1"

    channel = ScriptedChannel(
        ["NG-123456", "Yes, it's the same issue: the pole is still broken", "broken", "asap", "yes"]
    )
    second = await world.runner(day=DAY_TWO).run(channel)

    recall_reply = agent_lines(second)[1]  # after the greeting: the turn that gave the order number
    assert recall_reply == (  # the order number alone: no issue line (TASK-024)
        "I see you contacted us on 5 December about a damaged item: ticket TKT-1. "
        "Is this about the same issue, or something new?"
    )
    assert second.recall is not None
    assert [c.conversation_id for c in second.recall.contacts] == [first.conversation_id]
    assert second.recall.asked_turn == 2
    assert second.recall.same_issue is True
    assert second.related_ticket_ids == ["TKT-1"]
    assert second.previous_conversation_ids == [first.conversation_id]
    assert second.status == "complete"
    assert sum("TKT-1" in text for text in agent_lines(second)) == 1  # said once


async def test_the_recall_is_said_once_and_the_brief_tells_the_model_from_then_on():
    world = World()
    await world.first_conversation()
    model = FakeChatModel()

    await world.runner(model, day=DAY_TWO).run(
        ScriptedChannel(["NG-123456", "No, something new: the stove leaks gas", "broken"])
    )

    briefs = [
        m.content for request in model.requests for m in request if "<ticket_state>" in m.content
    ]
    assert "Previous contacts" not in briefs[0]  # the turn that gave the order number
    assert "TKT-1" in briefs[-1] and "said this is a new issue" in briefs[-1]


async def test_something_new_is_recalled_but_not_linked():
    world = World()
    await world.first_conversation()

    second = await world.runner(day=DAY_TWO).run(
        ScriptedChannel(["NG-123456", "No, it's something new", "The stove leaks gas at the valve"])
    )

    assert second.recall is not None and second.recall.same_issue is False
    assert second.related_ticket_ids == [] and second.previous_conversation_ids == []


async def test_an_unclear_answer_links_nothing():
    world = World()
    await world.first_conversation()

    second = await world.runner(day=DAY_TWO).run(
        ScriptedChannel(["NG-123456", "The stove leaks gas at the valve"])
    )

    assert second.recall is not None and second.recall.same_issue is None
    assert second.related_ticket_ids == []


async def test_answering_the_question_is_not_a_reask_of_the_field_being_asked_for():
    world = World()
    await world.first_conversation()
    runner = world.runner(day=DAY_TWO)
    start = await runner.start(ChannelKind.TEXT)
    asked = await runner.step(start.snapshot, "NG-123456")

    answered = await runner.step(asked.snapshot, "No, it's something new")

    assert answered.snapshot.state.reasks == {}


async def test_an_unknown_order_number_recalls_nothing_and_the_reply_is_the_models():
    world = World()
    await world.first_conversation()

    second = await world.runner(day=DAY_TWO).run(ScriptedChannel(["NG-654321"]))

    assert second.recall is None
    assert agent_lines(second)[1] == "Thanks, noted. What went wrong with your order?"


async def test_an_order_number_the_customer_never_said_recalls_nothing():
    world = World()
    await world.first_conversation()
    invented = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
            ),
            ModelResponse(text="What is your order number?"),
        ]
    )

    second = await world.runner(invented, day=DAY_TWO).run(ScriptedChannel(["hello there"]))

    assert second.draft.order_number is None  # the grounding check refused it
    assert second.recall is None
    assert not any("TKT-1" in text for text in agent_lines(second))


async def test_everything_in_one_message_hears_the_recall_before_the_read_back():
    world = World()
    await world.first_conversation()
    everything = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(
                        name="update_ticket",
                        arguments={
                            "order_number": "NG-123456",
                            "description": "The stove leaks gas at the valve",
                            "category": "damaged item",
                            "urgency": "high",
                        },
                    )
                ]
            )
        ]
    )

    second = await world.runner(everything, day=DAY_TWO).run(
        ScriptedChannel(["NG-123456: the stove leaks gas at the valve, damaged item, high"])
    )

    reply = agent_lines(second)[1]
    assert reply.startswith("I see you contacted us on 5 December")
    assert "Let me read your ticket back." in reply
    assert reply.index("TKT-1") < reply.index("Let me read your ticket back.")
    assert "same issue" not in reply  # the read-back's own question is the one to answer
    assert second.recall is not None and second.recall.asked_turn is None


async def test_the_same_contact_is_not_recalled_again_when_the_email_is_given_later():
    world = World()
    first_lines = [*FIRST_CONVERSATION[:-1], "yes"]
    await world.runner().run(ScriptedChannel(first_lines))
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
            ),
            ModelResponse(text="Thanks."),
            ModelResponse(
                tool_calls=[
                    ToolCall(name="update_ticket", arguments={"contact_email": "dana@example.com"})
                ]
            ),
            ModelResponse(text="Thanks, what went wrong?"),
        ]
    )

    second = await world.runner(model, day=DAY_TWO).run(
        ScriptedChannel(["NG-123456", "my email is dana@example.com"])
    )

    assert agent_lines(second)[2] == "Thanks, what went wrong?"
    assert second.recall is not None and len(second.recall.contacts) == 1
    # The first conversation gave no email, so this one can't match it.
    assert second.recall.contacts[0].email_matched is False


async def test_a_conversation_is_remembered_by_its_email_too():
    world = World()
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(name="update_ticket", arguments={"contact_email": "dana@example.com"})
                ]
            ),
            ModelResponse(text="Thanks, and your order number?"),
        ]
    )
    first = await world.runner(model).run(ScriptedChannel(["dana@example.com"]))
    email_again = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(name="update_ticket", arguments={"contact_email": "Dana@Example.com"})
                ]
            ),
            ModelResponse(text="Thanks."),
        ]
    )

    second = await world.runner(email_again, day=DAY_TWO).run(
        ScriptedChannel(["it's Dana@Example.com"])
    )

    assert second.recall is not None
    assert [c.conversation_id for c in second.recall.contacts] == [first.conversation_id]
    assert "wasn't finished" in agent_lines(second)[1]
    assert "dana@example.com" not in agent_lines(second)[1].lower()


async def test_a_spanish_conversation_hears_the_recall_in_spanish():
    world = World()
    await world.first_conversation()

    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
            ),
            ModelResponse(text="Gracias. ¿Qué salió mal?"),
        ]
    )

    second = await world.runner(model, day=DAY_TWO).run(
        ScriptedChannel(["Hola, mi número de pedido es NG-123456, por favor"])
    )

    assert second.language == "es"
    assert "5 de diciembre" in agent_lines(second)[1]
    assert "¿Es por el mismo problema o por algo nuevo?" in agent_lines(second)[1]


async def test_the_web_path_recalls_across_two_step_wise_conversations():
    world = World()
    first_runner = world.runner()
    step = await first_runner.start(ChannelKind.TEXT)
    for said in FIRST_CONVERSATION:
        step = await world.runner().step(step.snapshot, said)
    assert step.snapshot.record.ticket is not None

    second = await world.runner(day=DAY_TWO).start(ChannelKind.TEXT)
    turn = await world.runner(day=DAY_TWO).step(second.snapshot, "NG-123456")

    assert "TKT-1" in turn.replies[0]
    assert turn.snapshot.record.recall is not None


async def test_a_memory_store_that_is_down_never_breaks_the_conversation():
    world = World(InMemoryMemoryStore(fail_with=MemoryUnavailableError("memory store timed out")))

    record = await world.first_conversation()

    assert record.status == "complete"
    memory_errors = [(e.stage, e.kind) for e in record.errors if e.stage is ErrorStage.MEMORY]
    assert memory_errors == [("memory", "memory_unavailable")] * 2  # the recall, then remember
    stored = world.repository.get(record.conversation_id)
    assert len([e for e in stored.errors if e.stage is ErrorStage.MEMORY]) == 2  # in the save
    assert agent_lines(record)[1] == "Thanks, noted. What went wrong with your order?"


async def test_without_memory_nothing_is_recalled_or_remembered():
    repository = InMemoryConversationRepository()
    runner = SessionRunner(
        agent=IntakeAgent(FakeChatModel()),
        repository=repository,
        clock=FakeClock(DAY_ONE, tick=timedelta(seconds=1)),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)]), timeout_s=5.0),
    )

    record = await runner.run(ScriptedChannel(FIRST_CONVERSATION))

    assert record.status == "complete" and record.recall is None


# --- Safer recall (TASK-024) ---------------------------------------------------------------------


def order_then_email_model(email):
    return FakeChatModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
            ),
            ModelResponse(text="Thanks."),
            ModelResponse(
                tool_calls=[ToolCall(name="update_ticket", arguments={"contact_email": email})]
            ),
            ModelResponse(text="Thanks, what went wrong?"),
        ]
    )


async def first_with_email(world):
    """A finished first conversation that gave dana@example.com."""
    model = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(
                        name="update_ticket",
                        arguments={
                            "order_number": "NG-123456",
                            "contact_email": "dana@example.com",
                            "description": DESCRIPTION,
                        },
                    )
                ]
            ),
            ModelResponse(text="Thanks."),
        ]
    )
    return await world.runner(model).run(
        ScriptedChannel([f"NG-123456, dana@example.com. {DESCRIPTION}"])
    )


async def test_the_order_number_alone_never_reads_out_what_the_earlier_ticket_was_about():
    world = World()
    await first_with_email(world)

    second = await world.runner(day=DAY_TWO).run(ScriptedChannel(["NG-123456"]))

    said = agent_lines(second)[1]
    assert "wasn't finished" in said  # the first conversation stopped before its ticket
    assert DESCRIPTION not in said and "tent pole" not in said.lower()


async def test_the_same_email_given_later_matches_the_contact_for_the_brief_without_saying_more():
    world = World()
    await first_with_email(world)

    second = await world.runner(order_then_email_model("dana@example.com"), day=DAY_TWO).run(
        ScriptedChannel(["NG-123456", "my email is dana@example.com"])
    )

    assert agent_lines(second)[2] == "Thanks, what went wrong?"  # nothing said twice
    assert second.recall is not None and second.recall.contacts[0].email_matched is True


async def test_another_email_does_not_match_the_contact():
    world = World()
    await first_with_email(world)

    second = await world.runner(order_then_email_model("eve@example.com"), day=DAY_TWO).run(
        ScriptedChannel(["NG-123456", "my email is eve@example.com"])
    )

    assert second.recall is not None and second.recall.contacts[0].email_matched is False


async def test_order_number_and_the_same_email_together_hear_what_it_was_about():
    world = World()
    await first_with_email(world)
    both = FakeChatModel(
        [
            ModelResponse(
                tool_calls=[
                    ToolCall(
                        name="update_ticket",
                        arguments={
                            "order_number": "NG-123456",
                            "contact_email": "dana@example.com",
                        },
                    )
                ]
            ),
            ModelResponse(text="Thanks."),
        ]
    )

    second = await world.runner(both, day=DAY_TWO).run(
        ScriptedChannel(["NG-123456 and dana@example.com"])
    )

    assert "tent pole" in agent_lines(second)[1].lower()


async def test_resuming_unfinished_case_restores_saved_category_only_after_acceptance():
    world = World()
    first = await world.runner().run(ScriptedChannel(FIRST_CONVERSATION[:3]))
    assert first.ticket is None and first.draft.category == "damaged_item"
    runner = world.runner(day=DAY_TWO)
    start = await runner.start(ChannelKind.TEXT)
    offer = await runner.step(start.snapshot, "NG-123456")
    assert "continue" in offer.replies[0].lower()
    assert offer.snapshot.record.draft.category is None
    no = await runner.step(offer.snapshot, "No, something new")
    assert no.snapshot.record.draft.category is None
    yes = await runner.step(offer.snapshot, "Yes, same issue")
    assert yes.snapshot.record.previous_conversation_ids == [first.conversation_id]
    assert yes.snapshot.record.draft.category == "damaged_item"
    assert first.draft.description != yes.snapshot.record.draft.description


async def test_terminal_resumes_customer_owned_record_with_full_wording():
    world = World()
    old = await world.runner().run(ScriptedChannel(FIRST_CONVERSATION[:3]))
    resumed = await world.runner(day=DAY_TWO).run(ScriptedChannel(["asap", "yes"]), resume=old)
    assert resumed.ticket.description == DESCRIPTION
    assert resumed.ticket.order_number == "NG-123456"
    assert resumed.previous_conversation_ids == [old.conversation_id]
    assert resumed.conversation_id != old.conversation_id


async def test_frustration_offers_human_help_and_yes_routes_instead_of_submitting():
    world = World()
    runner = world.runner()
    step = await runner.start(ChannelKind.TEXT)
    for said in FIRST_CONVERSATION[:-1]:
        step = await runner.step(step.snapshot, said)
    offered = await runner.step(step.snapshot, "I'm really frustrated")
    assert "human" in offered.replies[-1]
    assert offered.snapshot.record.ticket is None
    yes = await runner.step(offered.snapshot, "yes")
    assert yes.snapshot.record.close_reason == "human_review"
    assert yes.snapshot.record.ticket is None
    assert yes.snapshot.record.draft.urgency == "high"


async def test_direct_human_request_routes_without_requiring_ticket_fields():
    for text in (
        "I want to speak to a human",
        "Quiero hablar con una persona",
        "Quero falar com um atendente",
    ):
        runner = World().runner()
        step = await runner.start(ChannelKind.TEXT)
        result = await runner.step(step.snapshot, text)
        assert result.snapshot.record.close_reason == "human_review"
        assert result.snapshot.record.draft.urgency is None


async def test_declining_human_review_keeps_draft_for_confirmation():
    runner = World().runner()
    step = await runner.start(ChannelKind.TEXT)
    for said in FIRST_CONVERSATION[:-1]:
        step = await runner.step(step.snapshot, said)
    offer = await runner.step(step.snapshot, "I'm fed up")
    declined = await runner.step(offer.snapshot, "no thanks")
    assert declined.snapshot.record.close_reason is None
    assert "read your ticket back" in declined.replies[-1]
    assert (await runner.step(declined.snapshot, "yes")).snapshot.record.ticket is not None


async def test_order_in_frustration_message_is_kept_before_handoff_offer():
    runner = World().runner()
    step = await runner.start(ChannelKind.TEXT)
    step = await runner.step(step.snapshot, "I'm frustrated. My order number is NG-123456.")
    assert step.snapshot.record.draft.order_number == "NG-123456"
    assert "human" in step.replies[-1]


async def test_negated_request_does_not_escalate_or_offer():
    for text in (
        "I don't want to speak to a human",
        "I'm not frustrated",
        "No quiero hablar con una persona",
    ):
        runner = World().runner()
        step = await runner.start(ChannelKind.TEXT)
        result = await runner.step(step.snapshot, text)
        assert not result.snapshot.state.closed and not result.snapshot.state.review_offered


async def test_short_portuguese_frustration_is_acknowledged_in_portuguese():
    runner = World().runner()
    step = await runner.start(ChannelKind.TEXT)
    offer = await runner.step(step.snapshot, "Estou frustrado")
    assert "pessoa" in offer.replies[0]


async def test_repeated_indirect_frustration_offers_review_only_with_consent():
    for first, second, yes in [
        ("I already explained that.", "I already told you that.", "yes"),
        ("Ya se lo expliqué.", "Ya te lo dije.", "sí"),
        ("Eu já expliquei isso.", "Eu já te disse isso.", "sim"),
    ]:
        runner = World().runner()
        start = await runner.start(ChannelKind.TEXT)
        reminder = await runner.step(start.snapshot, first)
        assert not reminder.snapshot.state.review_offered
        offered = await runner.step(reminder.snapshot, second)
        assert offered.snapshot.state.review_offered and not offered.snapshot.state.closed
        result = await runner.step(offered.snapshot, yes)
        assert result.snapshot.record.close_reason == "human_review"


async def test_asking_why_the_customer_has_to_repeat_themselves_offers_review():
    for text in [
        "Why do I have to repeat myself?",
        "¿Por qué tengo que repetirlo?",
        "Por que tenho que repetir isso?",
    ]:
        runner = World().runner()
        start = await runner.start(ChannelKind.TEXT)
        result = await runner.step(start.snapshot, text)
        assert result.snapshot.state.review_offered and result.snapshot.record.ticket is None


async def test_neutral_repetition_and_declining_an_offer_do_not_trigger_escalation():
    runner = World().runner()
    step = await runner.start(ChannelKind.TEXT)
    for text in [
        "I already told the courier.",
        "I already told the courier.",
        "Actually, the order is NG-123456.",
        "Actually, the order is NG-123456.",
    ]:
        step = await runner.step(step.snapshot, text)
        assert not step.snapshot.state.review_offered and not step.snapshot.state.closed
    step = await runner.step(step.snapshot, "Why do I have to repeat myself?")
    step = await runner.step(step.snapshot, "No thanks")
    step = await runner.step(step.snapshot, "I already explained that.")
    assert not step.snapshot.state.review_offered and step.snapshot.record.ticket is None


async def test_complaint_about_explaining_again_preserves_details_and_asks_permission():
    for complaint in [
        "This is the third time I've explained this.",
        "Es la tercera vez que lo explico.",
        "É a terceira vez que explico isso.",
    ]:
        runner = World().runner()
        start = await runner.start(ChannelKind.TEXT)
        offered = await runner.step(start.snapshot, f"NG-123456. {complaint}")
        assert offered.snapshot.state.review_offered and not offered.snapshot.state.closed
        assert offered.snapshot.record.draft.order_number == "NG-123456"


async def test_frustration_can_describe_something_that_never_arrived():
    runner = World().runner()
    start = await runner.start(ChannelKind.TEXT)
    step = await runner.step(start.snapshot, "I'm frustrated my order never arrived.")
    assert step.snapshot.state.review_offered and not step.snapshot.state.closed
