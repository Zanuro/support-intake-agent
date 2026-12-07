"""Knowledge-base questions through the whole session (PRD 004): the lookup is stored in the record,
the ticket flow (caps, read-back, confirmation) is unchanged, and an answer is never dropped."""

import json
from datetime import UTC, datetime
from pathlib import Path

from intake_agent.agent import IntakeAgent
from intake_agent.agent.replies import read_back
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.intake_state import Caps
from intake_agent.domain.record import ErrorStage, KbLookup, Speaker
from intake_agent.domain.ticket import TicketDraft
from intake_agent.knowledge import (
    BM25KnowledgeBase,
    KnowledgeSearchError,
    Passage,
    load_articles,
)
from intake_agent.knowledge.fake import FakeKnowledgeBase
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
KNOWLEDGE_DIR = Path(__file__).parents[2] / "knowledge_base"
REFUNDS = Passage(
    article_id="refund-policy",
    title="Refund policy",
    section="How long a refund takes",
    text="Banks usually take 5 to 10 business days to show it on a statement.",
    score=8.712,
)
QUESTION = "How long do refunds take?"
ANSWER = "Our Refund policy article says banks take 5 to 10 business days."
FULL = {
    "order_number": "NG-123456",
    "description": "The tent pole snapped the first time I set it up",
    "category": "damaged item",
    "urgency": "high",
}
FULL_MESSAGE = "NG-123456, the tent pole snapped the first time I set it up, damaged item, high"
SUMMARY = json.dumps(
    {
        "summary": "The customer asked about refunds and reported an order problem.",
        "key_points": ["The customer asked how long refunds take."],
        "customer_goal": "Get help with an order.",
        "next_action": "Review the record.",
    }
)


def tool_call(name, **arguments):
    return ModelResponse(tool_calls=[ToolCall(name=name, arguments=arguments)])


def runner(model, repository, knowledge, caps=None):
    return SessionRunner(
        agent=IntakeAgent(model, knowledge=knowledge),
        repository=repository,
        clock=FakeClock(START),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[SUMMARY]), timeout_s=5),
        caps=caps,
    )


def agent_lines(record):
    return [t.text for t in record.turns if t.role is Speaker.AGENT]


async def test_a_question_mid_intake_is_answered_stored_and_the_ticket_still_completes():
    repository = InMemoryConversationRepository()
    model = FakeChatModel(
        [tool_call("search_knowledge_base", query="refund time"), ModelResponse(text=ANSWER)]
    )
    customer = [QUESTION, "NG-123456", FULL["description"], "broken", "asap", "yes"]

    record = await runner(model, repository, FakeKnowledgeBase([REFUNDS])).run(
        ScriptedChannel(customer)
    )

    stored = repository.get(record.conversation_id)
    assert agent_lines(stored)[1] == ANSWER
    assert stored.kb_lookups == [
        KbLookup(
            turn=1,
            query="refund time",
            article_ids=["refund-policy"],
            top_score=8.712,
            titles=["Refund policy"],
        )
    ]
    assert stored.status == "complete"
    assert stored.ticket is not None


async def test_a_question_does_not_use_up_the_attempts_for_the_asked_field():
    repository = InMemoryConversationRepository()
    model = FakeChatModel(
        [tool_call("search_knowledge_base", query="refund time"), ModelResponse(text=ANSWER)]
    )
    one_attempt = Caps(max_reasks_per_field=1)

    record = await runner(model, repository, FakeKnowledgeBase([REFUNDS]), one_attempt).run(
        ScriptedChannel([QUESTION])
    )

    assert record.close_reason == "input_ended"  # not reask_cap: the customer only asked


async def test_an_answer_given_instead_of_confirming_comes_before_the_new_read_back():
    repository = InMemoryConversationRepository()
    model = FakeChatModel(
        [
            tool_call("update_ticket", **FULL),
            tool_call("search_knowledge_base", query="refund time"),
            ModelResponse(text=ANSWER),
        ]
    )
    customer = [FULL_MESSAGE, f"Before I confirm: {QUESTION.lower()}", "yes"]

    record = await runner(model, repository, FakeKnowledgeBase([REFUNDS])).run(
        ScriptedChannel(customer)
    )

    stored = repository.get(record.conversation_id)
    lines = agent_lines(stored)
    draft = TicketDraft.model_validate(stored.draft.model_dump())
    assert lines[2] == f"{ANSWER} {read_back(draft)}"
    assert stored.status == "complete"


async def test_a_question_and_the_last_missing_value_in_one_message_get_answer_then_read_back():
    """The model saves the values and searches in one response; it still answers before code
    reads the ticket back."""
    repository = InMemoryConversationRepository()
    both = ModelResponse(
        tool_calls=[
            ToolCall(name="update_ticket", arguments=FULL),
            ToolCall(name="search_knowledge_base", arguments={"query": "refund time"}),
        ]
    )
    model = FakeChatModel([both, ModelResponse(text=ANSWER)])

    record = await runner(model, repository, FakeKnowledgeBase([REFUNDS])).run(
        ScriptedChannel([f"{FULL_MESSAGE}. {QUESTION}", "yes"])
    )

    stored = repository.get(record.conversation_id)
    assert agent_lines(stored)[1] == f"{ANSWER} {read_back(stored.draft)}"
    assert stored.status == "complete"


async def test_a_failed_search_is_recorded_under_the_knowledge_stage_and_the_turn_goes_on():
    repository = InMemoryConversationRepository()
    reply = "I can't check that right now; the support team will follow up. Your order number?"
    model = FakeChatModel(
        [tool_call("search_knowledge_base", query="refund time"), ModelResponse(text=reply)]
    )
    knowledge = FakeKnowledgeBase(error=KnowledgeSearchError("index unavailable"))

    record = await runner(model, repository, knowledge).run(ScriptedChannel([QUESTION]))

    stored = repository.get(record.conversation_id)
    assert agent_lines(stored)[1] == reply
    assert [(e.stage, e.kind) for e in stored.errors] == [
        (ErrorStage.KNOWLEDGE, "knowledge_search_failed")
    ]
    assert stored.kb_lookups == []


async def test_offline_the_unscripted_fake_model_answers_a_question_from_the_real_articles():
    """`make chat` without a model runtime: a message ending in '?' goes through the search tool
    over the provided knowledge base; the reply names the article, then asks for the field."""
    repository = InMemoryConversationRepository()
    knowledge = BM25KnowledgeBase(load_articles(KNOWLEDGE_DIR))
    customer = [QUESTION, "NG-123456", FULL["description"], "broken", "asap", "yes"]

    record = await runner(FakeChatModel(), repository, knowledge).run(ScriptedChannel(customer))

    stored = repository.get(record.conversation_id)
    answer = agent_lines(stored)[1]
    assert answer.startswith('From our "Refund policy" article:')
    assert answer.endswith("What's your order number? It looks like NG-123456.")
    assert [x.article_ids[0] for x in stored.kb_lookups] == ["refund-policy"]
    assert stored.status == "complete"


async def test_a_real_citation_does_not_authorize_an_invented_refund_deadline():
    model = FakeChatModel(
        [
            tool_call("search_knowledge_base", query="refund time"),
            ModelResponse(text="Our Refund policy promises a refund within 90 days."),
        ]
    )
    record = await runner(
        model, InMemoryConversationRepository(), FakeKnowledgeBase([REFUNDS])
    ).run(ScriptedChannel(["Can my refund take 90 days?"]))
    answer = agent_lines(record)[1]
    assert "90" not in answer and "don't have that information" in answer


async def test_an_unsuccessful_tool_loop_answers_the_question_before_the_read_back():
    malformed = tool_call("search_knowledge_base", query="x" * 301)
    model = FakeChatModel([tool_call("update_ticket", **FULL), malformed, malformed, malformed])
    record = await runner(model, InMemoryConversationRepository(), FakeKnowledgeBase()).run(
        ScriptedChannel([FULL_MESSAGE, "Is there a loyalty program?", "yes"])
    )
    assert "don't have that information" in agent_lines(record)[2]
    assert record.ticket is not None


async def test_failed_search_cannot_lend_authority_to_a_numeric_claim():
    model = FakeChatModel(
        [
            tool_call("search_knowledge_base", query="refund time"),
            ModelResponse(text="A refund is guaranteed within 42 days."),
        ]
    )
    record = await runner(
        model,
        InMemoryConversationRepository(),
        FakeKnowledgeBase(error=KnowledgeSearchError("offline")),
    ).run(ScriptedChannel([QUESTION]))
    assert "42" not in agent_lines(record)[1]
    assert "don't have that information" in agent_lines(record)[1]


async def test_a_day_count_in_a_passage_cannot_be_quoted_as_weeks():
    model = FakeChatModel(
        [
            tool_call("search_knowledge_base", query="refund time"),
            ModelResponse(text="The Refund policy allows 10 weeks."),
        ]
    )
    record = await runner(
        model, InMemoryConversationRepository(), FakeKnowledgeBase([REFUNDS])
    ).run(ScriptedChannel([QUESTION]))
    assert "don't have that information" in agent_lines(record)[1]
