"""Facts tied to a condition (TASK-055): an article that gives different numbers for different
cases ("Tents: 2 years. Boots: 1 year.") lists each case's words, and a policy answer must not
give one case's number to another case."""

from pathlib import Path

import pytest

from intake_agent.knowledge import KnowledgeBaseError, load_articles, parse_article
from intake_agent.knowledge.articles import parse_facts
from intake_agent.knowledge.facts import Fact, misplaced_facts

WARRANTY = parse_facts(
    "[2 years = tent, tents, tienda, tiendas, carpa, barraca; "
    "2 years = sleeping bag, sleeping bags, saco de dormir, sacos de dormir; "
    "1 year = boots, botas]",
    source="warranty-policy.md",
)
SHIPPING = parse_facts(
    "[3 to 5 business days = standard, estándar, padrão; "
    "1 to 2 business days = express, exprés, expresso; "
    "$19 = express, exprés, expresso; $6.95 = standard, estándar, padrão]",
    source="shipping-and-tracking.md",
)


def test_facts_are_parsed_into_quantities_and_folded_case_words():
    assert WARRANTY[2] == Fact(quantities=frozenset({("1", "years")}), terms=("boots", "botas"))
    assert SHIPPING[0].quantities == frozenset({("3", "days"), ("5", "days")})
    assert SHIPPING[0].terms == ("standard", "estandar", "padrao")
    assert SHIPPING[3].quantities == frozenset({("6.95", "usd")})


@pytest.mark.parametrize(
    "raw",
    [
        "2 years = tents",  # not a [list]
        "[2 years tents]",  # no '='
        "[soon = tents]",  # no quantity
        "[2 years = ]",  # no case words
    ],
)
def test_a_broken_facts_line_names_the_file(raw):
    with pytest.raises(KnowledgeBaseError, match=r"warranty-policy\.md"):
        parse_facts(raw, source="warranty-policy.md")


@pytest.mark.parametrize(
    "reply",
    [
        "Boots have a 2-year warranty.",
        "Las botas tienen 2 años de garantía.",
        "As botas têm garantia de dois anos.",
        "Las botas tienen 2 años y las tiendas también.",
        "La garantía es de 1 año para las tiendas.",
        "Tents: 1 year. Boots: 1 year.",
        "Express shipping costs $6.95.",
        "El envío estándar tarda de 1 a 2 días hábiles.",
    ],
)
def test_a_number_given_to_the_wrong_case_is_found(reply):
    assert misplaced_facts(reply, (*WARRANTY, *SHIPPING))


@pytest.mark.parametrize(
    "reply",
    [
        "Boots: 1 year. Tents and sleeping bags: 2 years.",
        "Las botas tienen 1 año y las tiendas 2 años.",
        "La garantía es de 1 año para las botas y 2 años para las tiendas.",
        "Tents have 2 years, boots 1 year.",
        "A garantia das barracas é de 2 anos; a das botas, de 1 ano.",
        "Standard shipping takes 3 to 5 business days and express 1 to 2 business days.",
        "Express costs $19 and takes 1-2 business days.",
        "Warranty starts on delivery. It lasts 2 years.",  # no case named: nothing to check
        "Your boots are covered. Contact support with the order number NG-123456.",
        "Contact support within 7 days of the delivery date shown in the tracking.",
        "Boots, like tents, have 1 year.",
    ],
)
def test_numbers_given_to_their_own_case_pass(reply):
    assert misplaced_facts(reply, (*WARRANTY, *SHIPPING)) == []


def test_the_finding_names_the_case_the_number_and_what_the_article_gives():
    [finding] = misplaced_facts("Las botas tienen 2 años de garantía.", WARRANTY)

    assert finding == "botas: 2 years (the article gives 1 year)"


def test_an_article_can_list_facts_in_its_front_matter():
    article = parse_article(
        "---\nid: warranty-policy\ntitle: Warranty policy\ncategory: damaged_item\n"
        "tags: [warranty]\nfacts: [1 year = boots, botas]\n---\n# Warranty policy\n\n"
        "Boots: 1 year.\n",
        source="warranty-policy.md",
    )

    assert article.facts == (
        Fact(quantities=frozenset({("1", "years")}), terms=("boots", "botas")),
    )


PROVIDED = load_articles(Path(__file__).parents[2] / "knowledge_base")
ALL_FACTS = [fact for article in PROVIDED for fact in article.facts]


@pytest.mark.parametrize("article", PROVIDED, ids=lambda a: a.id)
def test_the_provided_articles_own_text_gives_every_number_to_its_own_case(article):
    """Each article read back as an answer must pass, also next to every other article's facts
    (two articles are often returned together)."""
    for section in article.sections:
        assert misplaced_facts(section.text, article.facts) == []
        assert misplaced_facts(section.text, ALL_FACTS) == []


def test_articles_that_give_different_numbers_for_different_cases_list_their_facts():
    with_facts = {a.id for a in PROVIDED if a.facts}

    assert {"warranty-policy", "shipping-and-tracking", "delivery-delays", "refund-policy"} <= (
        with_facts
    )
