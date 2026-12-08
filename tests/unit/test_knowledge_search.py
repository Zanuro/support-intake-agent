"""BM25 retrieval over the knowledge base: deterministic, pure Python, heading-aware chunks, title
and tags boosted, a score floor that turns a poor match into "nothing found"."""

from pathlib import Path

import pytest

from intake_agent.knowledge import BM25KnowledgeBase, NoKnowledge, load_articles, parse_article
from intake_agent.knowledge.bm25 import stem, tokens


@pytest.mark.parametrize(
    "forms",
    [
        ["refund", "refunds", "refunded", "refunding"],
        ["ship", "ships", "shipped", "shipping"],
        ["deliver", "delivery", "deliveries", "delivered"],
        ["zip", "zipper", "zippers", "zipped"],
        ["exchange", "exchanges", "exchanged"],
        ["damage", "damaged"],
        ["order", "orders", "ordered"],
        ["warranty", "warranties"],
        ["box", "boxes"],
    ],
)
def test_word_forms_share_one_stem(forms):
    assert len({stem(form) for form in forms}) == 1


def test_tokens_are_lowercase_stems_without_stopwords_or_punctuation():
    expected = [stem(word) for word in ["long", "refunds", "take", "uk"]]

    assert tokens("How long do REFUNDS take, if I'm in the UK?") == expected


def article(article_id, title, sections, tags="", category="other"):
    body = "\n\n".join(f"## {heading}\n\n{text}" for heading, text in sections)
    text = (
        f"---\nid: {article_id}\ntitle: {title}\ncategory: {category}\ntags: [{tags}]\n---\n"
        f"# {title}\n\n{body}\n"
    )
    return parse_article(text, source=f"{article_id}.md")


ARTICLES = [
    article(
        "refund-policy",
        "Refund policy",
        [
            ("How long a refund takes", "Banks take 5 to 10 business days to show the money."),
            ("Store credit", "Store credit is available at once."),
        ],
        tags="money back, reimbursement",
    ),
    article(
        "shipping-and-tracking",
        "Shipping and tracking",
        [("Delivery times", "Standard shipping takes 3 to 5 business days.")],
        tags="dispatch",
    ),
    article(
        "care-and-cleaning",
        "Care and cleaning",
        [("Tents", "Never put a tent in a washing machine.")],
    ),
]


def toy_knowledge(min_score=0.5):
    """Three toy articles: few chunks give small IDF values, so a lower floor than the real one."""
    return BM25KnowledgeBase(ARTICLES, min_score=min_score)


def test_the_best_matching_section_comes_first_with_its_article():
    found = toy_knowledge().search("how long until my refund shows up?", k=3)

    assert found[0].article_id == "refund-policy"
    assert found[0].title == "Refund policy"
    assert found[0].section == "How long a refund takes"
    assert "5 to 10 business days" in found[0].text
    assert found[0].score > 0
    assert [p.score for p in found] == sorted((p.score for p in found), reverse=True)


def test_a_word_only_in_the_tags_finds_the_article():
    found = toy_knowledge().search("can I get my money back", k=1)

    assert [p.article_id for p in found] == ["refund-policy"]


def test_at_most_k_passages_come_back():
    assert len(toy_knowledge().search("refund", k=3)) == 2  # both sections of the article
    assert len(toy_knowledge().search("refund", k=1)) == 1


def test_an_off_topic_question_finds_nothing():
    assert toy_knowledge().search("what is the capital of France?", k=3) == []


def test_matches_under_the_score_floor_are_dropped():
    assert toy_knowledge(min_score=50).search("refund", k=3) == []


def test_a_one_word_question_can_still_match():
    assert [p.article_id for p in toy_knowledge().search("reimbursement?", k=1)] == [
        "refund-policy"
    ]


def test_a_query_without_content_words_finds_nothing():
    assert toy_knowledge().search("what is it?", k=3) == []


def test_an_empty_knowledge_base_finds_nothing():
    assert BM25KnowledgeBase([]).search("refund", k=3) == []


def test_the_same_query_always_gets_the_same_passages():
    knowledge = toy_knowledge()

    assert knowledge.search("refund timing", k=3) == knowledge.search("refund timing", k=3)


KNOWLEDGE_DIR = Path(__file__).parents[2] / "knowledge_base"


@pytest.mark.parametrize(
    ("question", "article_id"),
    [
        ("How long do refunds take?", "refund-policy"),
        ("Do you have a warranty on boots?", "warranty-policy"),
        ("My zipper is stuck, what can I do?", "zipper-fixes"),
        ("I forgot my password", "account-and-password"),
        # Short Spanish and Portuguese questions find the English articles by their translated
        # tags (TASK-058); before, each of these found nothing.
        ("frete expresso custa", "shipping-and-tracking"),
        ("cuánto cuesta el envío exprés", "shipping-and-tracking"),
        ("garantia das botas", "warranty-policy"),
        ("quando o pacote conta como atrasado", "delivery-delays"),
        # TASK-062: small words in tags ("falta un artículo") had pulled this one away
        ("¿Cuántos días tengo para devolver un producto?", "return-policy"),
    ],
)
def test_the_provided_knowledge_base_answers_common_questions_first(question, article_id):
    found = BM25KnowledgeBase(load_articles(KNOWLEDGE_DIR)).search(question, k=3)

    assert found[0].article_id == article_id


def test_no_knowledge_finds_nothing_for_any_question():
    """The agent's default when it is given no knowledge base (e.g. in tests)."""
    assert NoKnowledge().search("How long do refunds take?", k=3) == []


def test_price_matching_requires_a_source_covering_that_policy():
    query = "Do you price match other stores?"
    articles = load_articles(Path("knowledge_base"))
    assert not BM25KnowledgeBase(articles).search(query, 3)
    policy = article("price-matching", "Price matching", [("Eligibility", "We match prices.")])
    assert BM25KnowledgeBase([*articles, policy]).search(query, 3)[0].article_id == "price-matching"


def test_warranty_period_finds_the_article_that_defines_it():
    assert (
        BM25KnowledgeBase(load_articles(Path("knowledge_base")))
        .search("warranty period", 3)[0]
        .article_id
        == "warranty-policy"
    )


@pytest.mark.parametrize(
    "question",
    ["¿qué cubre la garantía?", "o que cobre a garantia?", "Busca qué cubre la garantía"],
)
def test_a_question_with_one_known_word_gets_the_one_word_floor(question):
    """Words the index never saw add no evidence either way: "¿qué cubre la garantía?" has one
    indexed word, like "garantía" alone, so it gets the same floor (TASK-050)."""
    found = BM25KnowledgeBase(load_articles(KNOWLEDGE_DIR)).search(question, k=3)

    assert found and found[0].article_id == "warranty-policy"


@pytest.mark.parametrize(
    "question", ["What's the weather like in Denver tomorrow?", "Do you offer gift wrapping?"]
)
def test_an_english_question_keeps_the_full_floor_for_its_unknown_words(question):
    """The articles are English, so an English word the index never saw is a sign the question
    is off topic; one rare shared word ("denver", "offer") is not enough."""
    assert BM25KnowledgeBase(load_articles(KNOWLEDGE_DIR)).search(question, k=3) == []
