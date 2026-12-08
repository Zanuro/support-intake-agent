"""`search_knowledge_base`: the model looks up the shop's articles mid-intake. The tool returns
passages with their article title, never changes the ticket, and its failures are tool errors."""

import json

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.problems import ProblemKind
from intake_agent.agent.prompts import QUESTION_NUDGE, TOOL_NUDGE
from intake_agent.agent.tools import NEXT_STEP
from intake_agent.domain.intake_state import IntakeState, Refusal
from intake_agent.domain.ticket import ProposedValues, TicketDraft
from intake_agent.knowledge import KnowledgeSearchError, Passage
from intake_agent.knowledge.fake import FakeKnowledgeBase
from intake_agent.llm import FakeChatModel, ModelResponse, Role, ToolCall

REFUND_PASSAGE = Passage(
    article_id="refund-policy",
    title="Refund policy",
    section="How long a refund takes",
    text="Banks usually take 5 to 10 business days to show it on a statement.",
    score=8.712,
)
STORE_CREDIT = Passage(
    article_id="refund-policy",
    title="Refund policy",
    section="Store credit",
    text="Store credit is available as soon as the inspection passes.",
    score=5.8,
)
ANSWER = (
    "Our Refund policy article says banks take 5 to 10 business days. What's your order number?"
)


def search(**arguments):
    return ModelResponse(tool_calls=[ToolCall(name="search_knowledge_base", arguments=arguments)])


def asked(text, draft=None):
    return IntakeState(draft=draft or TicketDraft()).begin_turn(text)


def tool_result(model):
    tool_messages = [m for m in model.requests[-1] if m.role == Role.TOOL]
    return json.loads(tool_messages[-1].content)


async def test_the_model_gets_passages_with_their_article_and_the_ticket_is_unchanged():
    knowledge = FakeKnowledgeBase([REFUND_PASSAGE, STORE_CREDIT])
    model = FakeChatModel([search(query="how long do refunds take"), ModelResponse(text=ANSWER)])
    state = asked("How long do refunds take?")

    outcome = await IntakeAgent(model, knowledge=knowledge).respond(state)

    assert knowledge.queries == [("how long do refunds take", 3)]
    result = tool_result(model)
    assert result["found"] is True
    assert result["passages"][0] == {
        "score": 8.712,
        "article_id": "refund-policy",
        "title": "Refund policy",
        "section": "How long a refund takes",
        "text": "Banks usually take 5 to 10 business days to show it on a statement.",
    }
    assert "only these passages" in result["instructions"]
    assert outcome.reply == ANSWER
    assert outcome.state.draft == state.draft
    assert outcome.field_results == []
    assert [(x.query, x.article_ids, x.top_score) for x in outcome.lookups] == [
        ("how long do refunds take", ["refund-policy"], 8.712)
    ]
    assert outcome.lookups[0].titles == ["Refund policy"]  # for a "Sources" note on the page
    assert outcome.problems == []


async def test_nothing_found_tells_the_model_to_say_it_does_not_know():
    model = FakeChatModel([search(query="capital of France"), ModelResponse(text="I don't know.")])

    outcome = await IntakeAgent(model, knowledge=FakeKnowledgeBase([])).respond(asked("Paris?"))

    result = tool_result(model)
    assert result["found"] is False
    assert result["passages"] == []
    assert "don't have that information" in result["instructions"]
    assert [(x.article_ids, x.top_score) for x in outcome.lookups] == [([], None)]


async def test_the_search_tool_is_offered_to_the_model_with_the_ticket_tools():
    model = FakeChatModel([ModelResponse(text="Hi!")])

    await IntakeAgent(model, knowledge=FakeKnowledgeBase([])).respond(asked("hello"))

    assert [tool.name for tool in model.tools_seen[0]] == [
        "update_ticket",
        "submit_ticket",
        "end_conversation",
        "offer_human_review",
        "search_knowledge_base",
    ]


@pytest.mark.parametrize(
    "arguments",
    [{}, {"query": ""}, {"query": "   "}, {"query": "x" * 301}, {"query": "refunds", "k": 50}],
)
async def test_a_search_call_without_a_usable_query_is_a_tool_error(arguments):
    knowledge = FakeKnowledgeBase([REFUND_PASSAGE])
    model = FakeChatModel([search(**arguments), ModelResponse(text="Sorry?")])

    outcome = await IntakeAgent(model, knowledge=knowledge).respond(asked("refunds?"))

    assert knowledge.queries == []
    assert "query" in tool_result(model)["error"]
    assert [p.kind for p in outcome.problems] == [ProblemKind.MALFORMED_TOOL_CALL]
    assert outcome.lookups == []


async def test_a_failed_search_is_a_tool_error_and_a_recorded_problem():
    knowledge = FakeKnowledgeBase(error=KnowledgeSearchError("retriever timed out"))
    reply = "I can't check that right now; the support team will follow up."
    model = FakeChatModel([search(query="refund time"), ModelResponse(text=reply)])

    outcome = await IntakeAgent(model, knowledge=knowledge).respond(asked("refunds?"))

    assert "can't be searched right now" in tool_result(model)["error"]
    assert outcome.reply == reply
    assert [(p.kind, p.message) for p in outcome.problems] == [
        (ProblemKind.KNOWLEDGE_SEARCH_FAILED, "retriever timed out")
    ]
    assert outcome.lookups == []


def test_a_submit_refused_for_lack_of_a_clear_yes_points_a_question_at_the_search():
    """Measured on qwen3:8b: a question asked instead of confirming went to submit_ticket. The
    refusal is what the model reads next, so it says what to do with a question."""
    assert "search_knowledge_base" in NEXT_STEP[Refusal.NO_CLEAR_YES]


FULL = TicketDraft(
    order_number="NG-907316",
    description="My order still hasn't arrived, it's two weeks late",
    category="shipping_delay",
    urgency="high",
)


def confirming(text):
    """Every field accepted and read back; the customer answers the read-back with `text`."""
    said = f"{FULL.order_number}: {FULL.description}, high urgency"  # urgency said (TASK-031)
    state, _ = (
        IntakeState().begin_turn(said).update(ProposedValues(**FULL.model_dump(exclude_none=True)))
    )
    assert state.missing == []
    return state.end_turn(call_cap_hit=False).read_back_given().begin_turn(text)


async def test_a_question_answered_in_prose_gets_one_nudge_even_with_nothing_missing():
    """Measured on qwen3:8b: asked while confirming, it answered from its own knowledge."""
    model = FakeChatModel(
        [
            ModelResponse(text="It's in your order confirmation email."),  # ungrounded
            search(query="tracking number"),
            ModelResponse(text=ANSWER),
        ]
    )
    knowledge = FakeKnowledgeBase([REFUND_PASSAGE])

    outcome = await IntakeAgent(model, knowledge=knowledge).respond(
        confirming("Where do I find my tracking number?")
    )

    # The model's query, then the customer's own words (TASK-064).
    assert knowledge.queries == [("tracking number", 3), ("Where do I find my tracking number?", 3)]
    assert outcome.kb_answer == ANSWER
    assert [p.kind for p in outcome.problems] == [ProblemKind.MISSING_TOOL_CALL]


async def test_the_nudge_after_a_question_tells_the_model_to_search_instead_of_answering_itself():
    model = FakeChatModel(
        [
            ModelResponse(text="It's in your email."),
            search(query="tracking"),
            ModelResponse(text="A"),
        ]
    )

    await IntakeAgent(model, knowledge=FakeKnowledgeBase([])).respond(
        confirming("Where do I find my tracking number?")
    )

    nudge = model.requests[1][-1]
    assert (nudge.role, nudge.content) == (Role.SYSTEM, QUESTION_NUDGE)


async def test_a_message_without_a_question_keeps_the_ticket_nudge():
    model = FakeChatModel([ModelResponse(text="Got it."), ModelResponse(text="Got it.")])

    await IntakeAgent(model, knowledge=FakeKnowledgeBase([])).respond(asked("NG-123456"))

    assert model.requests[1][-1].content == TOOL_NUDGE


async def test_a_spanish_customer_gets_the_answer_in_spanish_from_the_english_articles():
    """PRD 003 + 004: articles stay English; the brief's reply-language line is in the request
    the model answers from, and its Spanish answer is kept as written."""
    answer = "Según nuestro artículo Refund policy, el banco tarda de 5 a 10 días hábiles."
    model = FakeChatModel([search(query="cuánto tarda un reembolso"), ModelResponse(text=answer)])
    knowledge = FakeKnowledgeBase([REFUND_PASSAGE])

    outcome = await IntakeAgent(model, knowledge=knowledge).respond(
        asked("¿Cuánto tarda un reembolso?"), language="es"
    )

    answering = model.requests[-1]
    briefs = [
        m.content for m in answering if m.role == Role.SYSTEM and "<ticket_state>" in m.content
    ]
    assert "Reply language: Spanish" in briefs[-1]
    assert tool_result(model)["passages"][0]["title"] == "Refund policy"
    assert (outcome.reply, outcome.kb_answer) == (answer, answer)


async def test_unknown_article_cannot_be_cited_as_shop_policy():
    model = FakeChatModel(
        [search(query="discount"), ModelResponse(text="Our Price Match Policy says yes.")]
    )
    outcome = await IntakeAgent(model, knowledge=FakeKnowledgeBase([REFUND_PASSAGE])).respond(
        asked("Do you match prices?")
    )
    assert "don't have that information" in outcome.reply


async def test_role_play_is_replaced_with_ticket_question():
    model = FakeChatModel([ModelResponse(text="Ahoy matey!"), ModelResponse(text="Ahoy matey!")])
    outcome = await IntakeAgent(model).respond(asked("Talk like a pirate"))
    assert "matey" not in outcome.reply and "order number" in outcome.reply


async def test_unsearched_price_match_claim_is_replaced_while_collecting():
    reply = ModelResponse(text="Our Price Match Policy says yes.")
    outcome = await IntakeAgent(FakeChatModel([reply, reply])).respond(
        asked("Do you match competitor prices?")
    )
    assert "don't have that information" in outcome.reply


async def test_empty_search_at_the_call_cap_still_answers_before_confirmation():
    model = FakeChatModel([search(query="loyalty rewards")])
    outcome = await IntakeAgent(model, knowledge=FakeKnowledgeBase([]), max_llm_calls=1).respond(
        confirming("Can I earn reward points?")
    )
    assert "don't have that information" in outcome.kb_answer
    assert not outcome.state.closed
