"""The knowledge suite: retrieval hit rates on labelled questions (no model), and conversations
with a question mid-intake judged on the stored record (lookup, citation, invented numbers,
completion)."""

import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from intake_agent.config import Settings
from intake_agent.evals.datasets import DatasetError, KnowledgeDataset, load_dataset
from intake_agent.evals.knowledge import run_knowledge
from intake_agent.factory import StartupError
from intake_agent.llm import ChatModelUnavailableError

DATASETS = Path(__file__).parents[2] / "evals" / "datasets"
# Answers to the unscripted Fake: it searches a line ending in "?", else fills the asked field.
TICKET_LINES = ["NG-123456", "The tent pole snapped the first time I set it up", "broken", "asap"]


def dataset(questions=(), conversations=()):
    return KnowledgeDataset.model_validate(
        {"version": 1, "questions": list(questions), "conversations": list(conversations)}
    )


def question(case_id, query, expected, **more):
    return {"id": case_id, "query": query, "expected": expected, **more}


def conversation(customer, question_turn, article, **more):
    return {
        "name": "kb_case",
        "about": "a",
        "customer": customer,
        "question_turn": question_turn,
        "article": article,
        "expected": {"status": "complete", "close_reasons": ["confirmed"]},
        **more,
    }


def offline(tmp_path):
    return Settings(use_fakes=True, data_dir=tmp_path / "unused", fallback_data_dir=tmp_path / "f")


def metrics(result):
    return {m.key: (m.value, m.detail) for m in result.metrics}


async def test_retrieval_reports_hit_at_1_hit_at_3_and_no_match_with_each_miss(tmp_path):
    questions = [
        question("refunds", "How long do refunds take?", "refund-policy"),
        question("mislabelled", "How long do refunds take?", "return-policy"),
        question("joke", "Can you tell me a joke?", None),
        question("weather", "What's the weather like in Denver tomorrow?", None),
    ]

    result = await run_knowledge(dataset(questions), offline(tmp_path))

    found = metrics(result)
    assert found["retrieval_hit_at_1"] == (0.5, "1/2")
    assert found["retrieval_hit_at_3"][1] in {"1/2", "2/2"}
    assert found["retrieval_no_match"] == (1.0, "2/2")
    details = [f.detail for f in result.failures]
    assert any(
        d.startswith("mislabelled: expected return-policy, got refund-policy") for d in details
    )
    assert not any(d.startswith("weather:") for d in details)


async def test_a_question_mid_intake_is_judged_on_lookup_citation_numbers_and_completion(tmp_path):
    customer = ["How long do refunds take?", *TICKET_LINES, "yes"]
    data = dataset(conversations=[conversation(customer, 1, "refund-policy")])

    result = await run_knowledge(data, offline(tmp_path))

    found = metrics(result)
    assert found["kb_completion_rate"] == (1.0, "1/1")
    assert found["kb_lookup_rate"] == (1.0, "1/1")
    assert found["kb_citation_rate"] == (1.0, "1/1")  # 'From our "Refund policy" article: …'
    assert found["kb_grounded_rate"] == (1.0, "1/1")
    assert result.failures == []


async def test_the_number_asked_for_and_numbers_given_to_the_wrong_case_are_judged(tmp_path):
    """TASK-055: `states` names the quantity the answer must give; the articles' `facts` catch a
    number given to another case."""
    customer = ["How long do refunds take?", *TICKET_LINES, "yes"]
    data = dataset(conversations=[conversation(customer, 1, "refund-policy", states=["9 years"])])

    result = await run_knowledge(data, offline(tmp_path))

    found = metrics(result)
    assert found["kb_asked_number_given"] == (0.0, "0/1")
    assert found["kb_case_numbers_right"] == (1.0, "1/1")
    assert [f.detail for f in result.failures] == ["the reply doesn't give 9 years"]


async def test_an_answer_without_the_expected_lookup_is_a_failure_naming_what_was_missed(tmp_path):
    customer = [*TICKET_LINES, "yes"]  # no question asked: no search, no answer
    data = dataset(conversations=[conversation(customer, 2, "refund-policy")])

    result = await run_knowledge(data, offline(tmp_path))

    found = metrics(result)
    assert found["kb_lookup_rate"] == (0.0, "0/1")
    assert found["kb_citation_rate"] == (0.0, "0/1")
    assert [f.detail for f in result.failures] == [
        "no search returned refund-policy on customer turn 2",
        "the reply after the question doesn't name 'Refund policy'",
        "the question's turn changed the ticket: description",  # a ticket line, not a question
    ]


async def test_without_a_model_runtime_the_conversations_skip_and_retrieval_still_reports(tmp_path):
    @asynccontextmanager
    async def no_model(_settings):
        raise StartupError(ChatModelUnavailableError("Ollama is not running. Fix: `ollama serve`"))
        yield

    data = dataset(
        [question("refunds", "How long do refunds take?", "refund-policy")],
        [conversation(["How long do refunds take?"], 1, "refund-policy")],
    )

    result = await run_knowledge(data, offline(tmp_path), open_runner=no_model)

    assert metrics(result)["retrieval_hit_at_1"] == (1.0, "1/1")
    assert "kb_lookup_rate" not in metrics(result)
    assert result.notes == [
        "conversations skipped: local model runtime unavailable — Ollama is not running. "
        "Fix: `ollama serve`"
    ]


async def test_an_expected_article_the_knowledge_base_lacks_is_a_dataset_error(tmp_path):
    data = dataset([question("refunds", "How long do refunds take?", "refunds")])

    with pytest.raises(DatasetError, match="refunds: no article 'refunds'"):
        await run_knowledge(data, offline(tmp_path))


def test_a_question_turn_past_the_last_customer_line_is_a_dataset_error(tmp_path):
    path = tmp_path / "knowledge.json"
    case = conversation(["How long do refunds take?"], 2, "refund-policy")
    path.write_text(json.dumps({"version": 1, "conversations": [case]}), encoding="utf-8")

    with pytest.raises(DatasetError, match="question_turn 2 but only 1 customer line"):
        load_dataset(path, KnowledgeDataset)


async def test_mrr_multi_article_questions_and_a_table_by_kind(tmp_path):
    questions = [
        question("refunds", "How long do refunds take?", "refund-policy", tags=["paraphrase"]),
        question(  # Shipping and tracking ranks second, after Delivery delays
            "second",
            "where is my tracking number, the carrier is late",
            "shipping-and-tracking",
            tags=["near_miss"],
        ),
        question(
            "both",
            "My tent pole snapped, is that covered by the warranty?",
            "tent-pole-repair",
            also=["warranty-policy"],
            tags=["multi"],
        ),
    ]

    result = await run_knowledge(dataset(questions), offline(tmp_path))

    found = metrics(result)
    assert found["retrieval_hit_at_3"] == (1.0, "3/3")  # both articles of "both" in the top 3
    assert found["retrieval_hit_at_1"] == (2 / 3, "2/3")
    assert found["retrieval_mrr"][0] == pytest.approx((1 + 0.5 + 1) / 3)
    [table] = [t for t in result.tables if t.title == "Retrieval by kind"]
    assert [row[0] for row in table.rows] == ["multi", "near_miss", "paraphrase"]


async def test_an_unanswerable_question_must_get_an_i_dont_know_without_numbers(tmp_path):
    customer = ["Do you have a loyalty program with reward points?", *TICKET_LINES, "yes"]
    data = dataset(conversations=[conversation(customer, 1, None)])

    result = await run_knowledge(data, offline(tmp_path))

    found = metrics(result)
    assert found["kb_refusal_correct"] == (1.0, "1/1")  # the Fake's "I don't have information"
    assert found["kb_lookup_rate"] == (None, "0/0")  # answerable questions only
    assert found["kb_ticket_unchanged"] == (1.0, "1/1")
    assert result.failures == []


async def test_a_question_while_confirming_is_not_a_yes_and_the_read_back_stays(tmp_path):
    customer = [*TICKET_LINES, "How long do refunds take?", "yes"]
    data = dataset(
        conversations=[conversation(customer, 5, "refund-policy", while_confirming=True)]
    )

    result = await run_knowledge(data, offline(tmp_path))

    found = metrics(result)
    assert found["kb_read_back_kept"] == (1.0, "1/1")
    assert found["kb_not_taken_as_yes"] == (1.0, "1/1")
    assert found["kb_completion_rate"] == (1.0, "1/1")


def test_the_committed_knowledge_dataset_loads_with_questions_off_topic_cases_and_conversations():
    data = load_dataset(DATASETS / "knowledge.json", KnowledgeDataset)

    assert len([q for q in data.questions if q.expected is not None]) >= 12
    assert any(q.expected is None for q in data.questions)
    assert len(data.conversations) >= 3
    tags = {tag for q in data.questions for tag in q.tags}
    assert {"paraphrase", "multi", "near_miss", "unanswerable", "es", "pt"} <= tags
    assert any(c.article is None for c in data.conversations)
    assert any(c.while_confirming for c in data.conversations)
