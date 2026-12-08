"""Replies code writes itself: the read-back and the closing lines (wording is pinned loosely)."""

import pytest

from intake_agent.agent.replies import (
    claims_submitted,
    closing_line,
    humanise,
    imitates_read_back,
    looks_cut_off,
    read_back,
    without_markdown,
)
from intake_agent.domain.fields import Category, FieldName, Urgency
from intake_agent.domain.intake_state import CloseReason
from intake_agent.domain.ticket import TicketDraft

DRAFT = TicketDraft(
    order_number="NG-123456",
    description="The tent pole snapped on first use",
    category=Category.DAMAGED_ITEM,
    urgency=Urgency.HIGH,
)


def test_read_back_states_every_value_in_friendly_words_and_asks_to_confirm():
    text = read_back(DRAFT)

    assert "NG-123456" in text
    assert "The tent pole snapped on first use" in text
    assert "a damaged item" in text and "high urgency" in text
    assert "damaged_item" not in text and "_" not in text
    assert "yes" in text.lower() and "change" in text.lower()
    assert "submitted" not in text.lower() and "created" not in text.lower()


@pytest.mark.parametrize("category", list(Category))
def test_every_category_and_urgency_has_a_friendly_label(category):
    for urgency in Urgency:
        text = read_back(DRAFT.model_copy(update={"category": category, "urgency": urgency}))
        assert category.value not in text or "_" not in category.value
        assert "_" not in text


def test_complete_closing_reads_the_ticket_id_back_and_spells_it():
    text = closing_line(CloseReason.CONFIRMED, missing=[], ticket_id="TKT-7K4Q2M")

    assert "TKT-7K4Q2M" in text
    assert "T K T, 7 K 4 Q 2 M" in text
    assert "submitted" in text.lower()


@pytest.mark.parametrize(
    "reason",
    [
        CloseReason.REASK_CAP,
        CloseReason.TURN_CAP,
        CloseReason.LLM_CALL_CAP,
        CloseReason.CANNOT_PROVIDE,
        CloseReason.OUT_OF_SCOPE,
    ],
)
def test_incomplete_closing_names_the_missing_fields_in_customer_words(reason):
    text = closing_line(reason, missing=[FieldName.ORDER_NUMBER, FieldName.URGENCY], ticket_id=None)

    assert "order number and urgency" in text
    assert "saved" in text and "_" not in text
    assert "is submitted" not in text.lower()


def test_closing_while_waiting_for_confirmation_says_the_ticket_is_not_submitted():
    text = closing_line(CloseReason.TURN_CAP, missing=[], ticket_id=None)

    assert "not confirmed" in text and "not submitted" in text


def test_goodbye_closing_says_what_was_saved():
    text = closing_line(CloseReason.CUSTOMER_LEFT, missing=[FieldName.URGENCY], ticket_id=None)

    assert "stop here" in text and "saved" in text and "urgency" in text


def test_read_back_adds_no_second_full_stop_after_a_description_that_has_one():
    text = read_back(DRAFT.model_copy(update={"description": "The pole snapped."}))

    assert '"The pole snapped."' in text and '."' + "." not in text


def test_missing_fields_are_listed_without_awkward_possessives():
    text = closing_line(
        CloseReason.CUSTOMER_LEFT, missing=[FieldName.CATEGORY, FieldName.URGENCY], ticket_id=None
    )

    assert "still needs: kind of problem and urgency" in text
    assert "your kind of problem" not in text


# --- the same lines in Spanish and Portuguese (PRD 003) ------------------------------------------


def test_read_back_in_spanish_says_values_in_spanish_and_keeps_the_customer_words():
    draft = DRAFT.model_copy(update={"description": "El palo de la tienda se rompió"})

    text = read_back(draft, "es")

    assert text.startswith("Le leo su ticket. Pedido NG-123456.")
    assert '"El palo de la tienda se rompió"' in text  # never translated
    assert "un artículo dañado, con urgencia alta" in text
    assert "¿Es todo correcto?" in text
    assert "_" not in text and "damaged" not in text


def test_read_back_in_portuguese():
    text = read_back(DRAFT.model_copy(update={"contact_email": "ana@example.com"}), "pt")

    assert "Pedido NG-123456." in text
    assert "um item danificado, com urgência alta" in text
    assert "E-mail: ana@example.com." in text
    assert text.endswith("Diga sim e eu envio, ou me diga o que mudar.")


@pytest.mark.parametrize(
    ("language", "words"),
    [("es", "Su número de ticket es TKT-7K4Q2M"), ("pt", "O número do seu ticket é TKT-7K4Q2M")],
)
def test_complete_closing_in_spanish_and_portuguese_spells_the_ticket_id(language, words):
    text = closing_line(
        CloseReason.CONFIRMED, missing=[], ticket_id="TKT-7K4Q2M", language=language
    )

    assert words in text
    assert "T K T, 7 K 4 Q 2 M" in text


@pytest.mark.parametrize("language", ["es", "pt"])
@pytest.mark.parametrize("reason", [r for r in CloseReason if r is not CloseReason.CONFIRMED])
def test_every_other_closing_is_translated(reason, language):
    english = closing_line(reason, missing=[FieldName.URGENCY], ticket_id=None)
    text = closing_line(reason, missing=[FieldName.URGENCY], ticket_id=None, language=language)

    assert text != english
    assert "Goodbye" not in text and "saved" not in text


def test_missing_fields_are_named_in_the_customer_language():
    missing = [FieldName.ORDER_NUMBER, FieldName.URGENCY]

    es = closing_line(CloseReason.REASK_CAP, missing=missing, ticket_id=None, language="es")
    pt = closing_line(CloseReason.REASK_CAP, missing=missing, ticket_id=None, language="pt")

    assert "número de pedido y urgencia" in es
    assert "número do pedido e urgência" in pt


@pytest.mark.parametrize(
    "reply",
    [
        "Le leo su ticket. Pedido NG-123456, urgencia media.",
        "Lo he registrado como un artículo dañado, con urgencia media.",
        "Vou ler o seu ticket: pedido NG-123456.",
        "Registrei como um item danificado, com urgência média.",
    ],
)
def test_a_model_reply_imitating_the_read_back_in_spanish_or_portuguese_is_caught(reply):
    assert imitates_read_back(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Su ticket ha sido creado.",
        "¡Listo! He enviado su ticket.",
        "Tu ticket fue enviado al equipo.",
        "Seu ticket foi criado com sucesso.",
        "Pronto, já enviei o seu ticket.",
        "O ticket está aberto agora.",
    ],
)
def test_a_premature_submit_claim_in_spanish_or_portuguese_is_caught(reply):
    assert claims_submitted(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Gracias. ¿Qué tan urgente es?",
        "Anoté el número de pedido. ¿Qué pasó con el artículo?",
        "Obrigado! Qual é a urgência?",
        "Por favor, envíe una foto si puede.",
    ],
)
def test_ordinary_spanish_and_portuguese_replies_are_not_submit_claims(reply):
    assert not claims_submitted(reply)


def test_snake_case_ids_in_a_model_reply_become_customer_words_in_its_language():
    assert (
        humanise("Lo registré como damaged_item.", "es") == "Lo registré como un artículo dañado."
    )
    assert humanise("Falta o order_number.", "pt") == "Falta o número do pedido."
    assert humanise("It's a damaged_item.") == "It's a a damaged item."


def test_single_word_enum_values_copied_into_a_spanish_reply_are_translated_too():
    reply = "Las categorías son: un artículo dañado, billing, account, other. ¿Urgencia high?"

    assert humanise(reply, "es") == (
        "Las categorías son: un artículo dañado, un problema de facturación, un problema con la "
        "cuenta, otro tipo de problema. ¿Urgencia urgencia alta?"
    )
    assert humanise("billing, account, other", "en") == "billing, account, other"


# --- Optional values added with the yes are confirmed in the closing line (TASK-031) -------


def test_the_closing_line_confirms_an_email_added_with_the_yes():
    added = {FieldName.CONTACT_EMAIL: "dana@example.com"}
    text = closing_line(CloseReason.CONFIRMED, missing=[], ticket_id="TKT-7K4Q2M", added=added)

    assert text.startswith("We'll reach you at dana@example.com.")
    assert "TKT-7K4Q2M" in text


def test_the_closing_line_confirms_a_name_added_with_the_yes():
    added = {FieldName.CUSTOMER_NAME: "Dana Whitfield"}
    text = closing_line(CloseReason.CONFIRMED, missing=[], ticket_id="TKT-7K4Q2M", added=added)

    assert "Dana Whitfield" in text.split("Thank you")[0]


@pytest.mark.parametrize(("language", "word"), [("es", "escribiremos"), ("pt", "Falaremos")])
def test_the_added_email_is_confirmed_in_the_conversation_language(language, word):
    added = {FieldName.CONTACT_EMAIL: "dana@example.com"}
    text = closing_line(
        CloseReason.CONFIRMED, missing=[], ticket_id="TKT-7K4Q2M", language=language, added=added
    )

    assert word in text and "dana@example.com" in text


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        (
            "¿Lo consideras **baja**, **media**, **alta** o **crítica**?",
            "¿Lo consideras baja, media, alta o crítica?",
        ),
        ("Is it __high__ or *critical*?", "Is it high or critical?"),
        ("Order NG-123456 * 2 items", "Order NG-123456 * 2 items"),
        ("No markup here.", "No markup here."),
    ],
)
def test_markdown_emphasis_is_removed_from_a_model_reply(text, plain):
    """TASK-050: the page shows replies as plain text and the voice reads them aloud, so "**alta**"
    would show (or be spoken) with its asterisks."""
    assert without_markdown(text) == plain


@pytest.mark.parametrize(
    "reply",
    [
        "Muy bien, gracias. ¿En qué puedo ayud",  # seen live on the fallback model (TASK-053)
        "Desconozco el tiempo;",
        "Thanks! Could you tell me your order",
        "Got it, and the urgency is",
        "Entendi. Qual é o número do seu pedido, por favor,",
        "¿Me puede decir su número de pedido.",  # an opened question never closed
    ],
)
def test_a_reply_that_stops_mid_sentence_looks_cut_off(reply):
    assert looks_cut_off(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Muy bien, gracias. ¿En qué puedo ayudarle?",
        "Thanks! What's your order number?",
        "Got it.",
        "¡Perfecto! ¿Y la urgencia?",
        'He said "fine."',
        "Noted (order NG-123456).",
        "Great, thanks! 🙂",
        "One moment…",
        "¿Qué tal? Bien.",
    ],
)
def test_a_complete_reply_does_not_look_cut_off(reply):
    assert not looks_cut_off(reply)
