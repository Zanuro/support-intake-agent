"""The catalog of lines code writes itself, in English, Spanish and Portuguese."""

from string import Formatter

import pytest

from intake_agent.agent.messages import (
    CATALOG,
    FIELD_WORDS,
    VALUE_WORDS,
    Line,
    field_words,
    line,
    say_value,
    translate,
)
from intake_agent.domain.fields import SPECS_BY_NAME, Category, FieldName, Urgency
from intake_agent.domain.language import Language

TRANSLATED = [Language.ES, Language.PT]


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


@pytest.mark.parametrize("key", list(Line))
def test_every_line_has_all_three_languages_with_the_same_placeholders(key):
    entries = CATALOG[key]

    assert set(entries) == set(Language), f"{key} lacks {set(Language) - set(entries)}"
    assert all(text.strip() for text in entries.values())
    english = placeholders(entries[Language.EN])
    assert all(placeholders(text) == english for text in entries.values())


@pytest.mark.parametrize("language", TRANSLATED)
@pytest.mark.parametrize("field", list(FieldName))
def test_every_field_has_customer_words_in_every_translated_language(field, language):
    words = FIELD_WORDS[language][field]

    assert words.label and words.question and words.hint


@pytest.mark.parametrize("language", TRANSLATED)
@pytest.mark.parametrize("value", [*Category, *Urgency])
def test_every_category_and_urgency_has_customer_words_in_every_translated_language(
    value, language
):
    assert VALUE_WORDS[language][value].strip()
    assert "_" not in VALUE_WORDS[language][value]


def test_a_line_is_written_in_the_asked_language_with_its_values():
    assert line(Line.READ_BACK_ORDER, "es", order="NG-123456") == "Pedido NG-123456."
    assert line(Line.GOODBYE, "pt") == "Tchau!"


def test_an_unsupported_language_gets_the_english_line():
    assert line(Line.GOODBYE, "fr") == line(Line.GOODBYE, "en") == "Goodbye!"


def test_a_missing_translation_falls_back_to_english():
    assert translate({Language.EN: "Goodbye!"}, "es") == "Goodbye!"


def test_english_field_words_are_the_field_specs():
    spec = SPECS_BY_NAME[FieldName.URGENCY]
    words = field_words(FieldName.URGENCY, "en")

    assert (words.label, words.question, words.hint) == (spec.label, spec.question, spec.hint)
    assert field_words(FieldName.URGENCY, "es").label == "urgencia"


def test_enum_values_are_said_in_the_customer_language():
    assert say_value(FieldName.CATEGORY, "damaged_item", "en") == "a damaged item"
    assert say_value(FieldName.CATEGORY, "damaged_item", "es") == "un artículo dañado"
    assert say_value(FieldName.URGENCY, "high", "pt") == "urgência alta"
    assert say_value(FieldName.ORDER_NUMBER, "NG-123456", "es") == "NG-123456"  # canonical


def test_the_english_greeting_stays_word_for_word_as_measured():
    # Measured A/B on qwen3:8b: adding "You can talk to me in English, Spanish or Portuguese." to
    # the greeting made the model guess the urgency early (correction_after_read_back 0/5 vs 5/5).
    assert line(Line.GREETING, "en") == (
        "Hi, this is Nimbus Gear support. I'll need your order number, what went wrong and how "
        "urgent it is. Let's start with your order number: it looks like NG-123456."
    )


@pytest.mark.parametrize("language", TRANSLATED)
def test_every_read_back_wording_maps_back_to_its_value(language):
    # A customer (or the model) echoing the read-back, "un artículo dañado", gives the same value.
    for value, words in VALUE_WORDS[language].items():
        field = FieldName.CATEGORY if value in set(Category) else FieldName.URGENCY
        assert SPECS_BY_NAME[field].normalise(words) == value, words


@pytest.mark.parametrize("language", list(Language))
def test_a_review_saved_locally_tells_the_customer_the_team_has_it_not_to_pass_it_on(language):
    # TASK-070: the voice demo said "Share it with your support contact", a step the customer
    # can't take; the record is stored where the support team reads it.
    text = line(Line.REVIEW_LOCAL, language).casefold()

    assert not any(word in text for word in ("share", "compárt", "compartilhe"))
    assert any(word in text for word in ("support team", "equipo de soporte", "equipe de suporte"))
