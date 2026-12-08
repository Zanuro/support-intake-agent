"""The search also runs on the customer's own words (TASK-064).

The model rewrites the question before it searches, and a rewording can lose the point: locally,
"¿Cuántos días tengo para devolver un producto?" was searched as "how long do returns take",
which finds the refund article and not the return window. The customer's words find the return
policy, so both searches run and their passages are merged: the model's best first, then the
customer's best, and so on."""

import json
from pathlib import Path

from intake_agent.agent import IntakeAgent
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.ticket import TicketDraft
from intake_agent.knowledge import BM25KnowledgeBase, Passage, load_articles
from intake_agent.knowledge.fake import FakeKnowledgeBase
from intake_agent.llm import FakeChatModel, ModelResponse, Role, ToolCall

KNOWLEDGE_DIR = Path(__file__).parents[2] / "knowledge_base"
QUESTION = "¿Cuántos días tengo para devolver un producto?"


def search(query):
    return ModelResponse(
        tool_calls=[ToolCall(name="search_knowledge_base", arguments={"query": query})]
    )


def found_articles(model):
    tool = [m for m in model.requests[-1] if m.role == Role.TOOL][-1]
    return [p["article_id"] for p in json.loads(tool.content)["passages"]]


def passage(article_id, score=5.0):
    return Passage(article_id=article_id, title=article_id, section="", text="x", score=score)


class ByQuery(FakeKnowledgeBase):
    def __init__(self, results):
        super().__init__([])
        self._results = results

    def search(self, query, k):
        self.queries.append((query, k))
        return self._results.get(query, [])[:k]


async def test_a_reworded_search_still_finds_the_article_the_customer_asked_about():
    knowledge = BM25KnowledgeBase(load_articles(KNOWLEDGE_DIR))
    model = FakeChatModel([search("how long do returns take"), ModelResponse(text="30 días.")])
    state = IntakeState(draft=TicketDraft()).begin_turn(QUESTION)

    outcome = await IntakeAgent(model, knowledge=knowledge).respond(state, language="es")

    articles = found_articles(model)
    assert articles[0] == "refund-policy"  # the model's best stays first
    assert "return-policy" in articles
    assert outcome.lookups[0].query == "how long do returns take"
    assert "return-policy" in outcome.lookups[0].article_ids


async def test_the_merge_alternates_searches_skips_repeats_and_keeps_three():
    knowledge = ByQuery(
        {
            "refund time": [passage("a"), passage("b"), passage("c")],
            QUESTION: [passage("a"), passage("d"), passage("e")],
        }
    )
    model = FakeChatModel([search("refund time"), ModelResponse(text="ok")])
    state = IntakeState(draft=TicketDraft()).begin_turn(QUESTION)

    await IntakeAgent(model, knowledge=knowledge).respond(state, language="es")

    assert found_articles(model) == ["a", "b", "d"]


async def test_one_search_when_the_model_searched_the_customer_words():
    knowledge = ByQuery({"How long do refunds take": [passage("refund-policy")]})
    model = FakeChatModel([search("How long do refunds take"), ModelResponse(text="ok")])
    state = IntakeState(draft=TicketDraft()).begin_turn("how long do refunds take?")

    await IntakeAgent(model, knowledge=knowledge).respond(state)

    assert len(knowledge.queries) == 1


async def test_the_customer_words_alone_are_used_when_the_model_query_finds_nothing():
    knowledge = ByQuery({QUESTION: [passage("return-policy")]})
    model = FakeChatModel([search("product days"), ModelResponse(text="ok")])
    state = IntakeState(draft=TicketDraft()).begin_turn(QUESTION)

    await IntakeAgent(model, knowledge=knowledge).respond(state, language="es")

    assert found_articles(model) == ["return-policy"]
