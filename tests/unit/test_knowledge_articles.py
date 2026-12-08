"""The provided knowledge base: markdown articles with front matter, loaded and checked at startup.
A broken article or folder raises KnowledgeBaseError naming the file and the problem."""

from pathlib import Path

import pytest

from intake_agent.agent.replies import claims_submitted, imitates_read_back
from intake_agent.knowledge import KnowledgeBaseError, load_articles, parse_article

REFUNDS = """---
id: refund-policy
title: Refund policy
category: return_refund
tags: [refund, money back]
---
# Refund policy

Refunds go back to the original payment method.

## How long a refund takes

Banks take 5 to 10 business days.
"""


def test_an_article_is_parsed_into_front_matter_and_heading_sections():
    article = parse_article(REFUNDS, source="refund-policy.md")

    assert article.id == "refund-policy"
    assert article.title == "Refund policy"
    assert article.category == "return_refund"
    assert article.tags == ("refund", "money back")
    assert [(s.heading, s.text) for s in article.sections] == [
        ("", "Refunds go back to the original payment method."),
        ("How long a refund takes", "Banks take 5 to 10 business days."),
    ]


def article_text(front_matter, body="# T\n\nSome facts here.\n"):
    return f"---\n{front_matter}\n---\n{body}"


GOOD_FRONT = "id: refund-policy\ntitle: Refund policy\ncategory: return_refund\ntags: [refund]"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("# Refund policy\n\nNo front matter.\n", "no front matter"),
        ("---\nid: refund-policy\ntitle: Refund policy\n# no closing fence\n", "not closed"),
        (article_text("id: refund-policy\ncategory: return_refund\ntags: []"), "missing 'title'"),
        (article_text(GOOD_FRONT.replace("return_refund", "refunds")), "unknown category"),
        (article_text(GOOD_FRONT + "\nthis line has no key"), "line 6"),
        (article_text(GOOD_FRONT.replace("[refund]", "refund")), "tags"),
        (article_text(GOOD_FRONT.replace("refund-policy", "Refund Policy!")), "id"),
        (article_text(GOOD_FRONT, body="# Only a title\n"), "no text"),
    ],
)
def test_a_broken_article_raises_an_error_naming_the_file_and_the_problem(text, problem):
    with pytest.raises(KnowledgeBaseError, match=r"refund-policy\.md") as raised:
        parse_article(text, source="refund-policy.md")

    assert problem in str(raised.value)


KNOWLEDGE_DIR = Path(__file__).parents[2] / "knowledge_base"


def write_article(folder, name, front=GOOD_FRONT):
    path = folder / name
    path.write_text(article_text(front), encoding="utf-8")
    return path


def test_a_folder_loads_every_article_sorted_by_id_and_skips_its_readme(tmp_path):
    write_article(tmp_path, "refund-policy.md")
    write_article(tmp_path, "care.md", GOOD_FRONT.replace("refund-policy", "care"))
    (tmp_path / "README.md").write_text("# About these articles\n", encoding="utf-8")

    articles = load_articles(tmp_path)

    assert [a.id for a in articles] == ["care", "refund-policy"]


def test_a_missing_folder_names_the_folder_and_the_setting(tmp_path):
    with pytest.raises(KnowledgeBaseError, match=r"not found.*INTAKE_KNOWLEDGE_DIR"):
        load_articles(tmp_path / "nowhere")


def test_a_folder_without_articles_is_an_error(tmp_path):
    (tmp_path / "README.md").write_text("# Nothing here\n", encoding="utf-8")

    with pytest.raises(KnowledgeBaseError, match="no articles"):
        load_articles(tmp_path)


def test_an_article_whose_id_is_not_its_file_name_is_an_error(tmp_path):
    write_article(tmp_path, "refunds.md")

    with pytest.raises(KnowledgeBaseError, match=r"refunds\.md: id 'refund-policy'.*file name"):
        load_articles(tmp_path)


def test_an_unreadable_article_is_an_error_naming_the_file(tmp_path):
    (tmp_path / "refund-policy.md").write_bytes(b"---\nid: \xff\xfe\n---\n")

    with pytest.raises(KnowledgeBaseError, match=r"refund-policy\.md: cannot read"):
        load_articles(tmp_path)


def test_the_provided_knowledge_base_loads_and_covers_the_common_customer_issues():
    articles = load_articles(KNOWLEDGE_DIR)

    assert 12 <= len(articles) <= 15
    assert {a.category for a in articles} >= {
        "shipping_delay",
        "damaged_item",
        "wrong_item",
        "return_refund",
        "billing",
        "account",
    }
    assert all(a.tags for a in articles)


def test_no_provided_article_reads_like_a_line_only_code_may_say():
    """An answer quoting an article must not trip the reply guards (they would replace it)."""
    sentences = [s.text for a in load_articles(KNOWLEDGE_DIR) for s in a.sections]

    assert [s for s in sentences if claims_submitted(s) or imitates_read_back(s)] == []


def test_titles_in_other_languages_are_optional_front_matter():
    """TASK-051: a Spanish reply names the article in Spanish ("la política de garantía"), so
    the citation check needs the translated titles."""
    translated = REFUNDS.replace(
        "tags: [refund, money back]",
        "tags: [refund, money back]\ntitles: [Política de reembolso, Política de reembolsos]",
    )

    assert parse_article(translated, source="refund-policy.md").titles == (
        "Política de reembolso",
        "Política de reembolsos",
    )
    assert parse_article(REFUNDS, source="refund-policy.md").titles == ()


def test_every_provided_article_has_spanish_and_portuguese_titles():
    for article in load_articles(Path(__file__).parents[2] / "knowledge_base"):
        assert len(article.titles) >= 2, article.id
