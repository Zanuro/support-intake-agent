import pytest

from intake_agent.domain.fields import CATEGORY_LABELS, FieldName, normalise_category
from intake_agent.domain.ticket import (
    IncompleteTicketError,
    ProposedValues,
    TicketDraft,
    apply,
    missing,
    to_ticket,
)


@pytest.mark.parametrize(
    "spoken",
    [
        "NG-123456",
        "ng-123456",
        "  NG 123456 ",
        "ng123456",
        "n g one two three four five six",
        "N G 1 2 3 4 5 6",
        "NG 123-456",
        "ng. one two three, four five six",
        "123456",  # the prefix is always NG, so customers may leave it out
    ],
)
def test_valid_order_number_is_normalised_into_the_draft(spoken):
    draft, results = apply(TicketDraft(), ProposedValues(order_number=spoken))

    assert draft.order_number == "NG-123456"
    assert [(r.field, r.accepted) for r in results] == [("order_number", True)]


def test_oh_is_read_as_zero_in_a_spoken_order_number():
    draft, _ = apply(TicketDraft(), ProposedValues(order_number="n g oh one two three four five"))

    assert draft.order_number == "NG-012345"


@pytest.mark.parametrize(
    ("proposed", "reason_code"),
    [
        ("NG-12", "wrong_length"),
        ("NG-1234567", "wrong_length"),
        ("n g one two three", "wrong_length"),
        ("AB-123456", "bad_format"),
        ("NG-12345X", "bad_format"),
        ("   ", "empty"),
    ],
)
def test_invalid_order_number_is_rejected_with_reason_and_hint(proposed, reason_code):
    previous = TicketDraft(order_number="NG-654321")

    draft, results = apply(previous, ProposedValues(order_number=proposed))

    assert draft == previous
    [result] = results
    assert not result.accepted
    assert result.reason_code == reason_code
    assert result.hint is not None
    assert "NG-" in result.hint and "6 digits" in result.hint


def test_wrong_digit_count_hint_says_how_many_digits_were_heard():
    _, [result] = apply(TicketDraft(), ProposedValues(order_number="n g one two three"))

    assert result.hint is not None
    assert "3 digits" in result.hint


def test_order_number_is_missing_until_a_valid_one_is_accepted():
    assert FieldName.ORDER_NUMBER in missing(TicketDraft())

    rejected, _ = apply(TicketDraft(), ProposedValues(order_number="NG-12"))
    assert FieldName.ORDER_NUMBER in missing(rejected)

    accepted, _ = apply(rejected, ProposedValues(order_number="NG-123456"))
    assert FieldName.ORDER_NUMBER not in missing(accepted)


def test_all_four_required_fields_are_missing_in_asking_order_and_optional_ones_never_are():
    assert missing(TicketDraft()) == ["order_number", "description", "category", "urgency"]

    draft, _ = apply(
        TicketDraft(),
        ProposedValues(
            order_number="NG-123456",
            description="The tent pole snapped on first use",
            category="broken",
            urgency="asap",
        ),
    )

    assert missing(draft) == []  # customer_name and contact_email are optional


@pytest.mark.parametrize(
    ("said", "category"),
    [
        ("damaged_item", "damaged_item"),
        ("Damaged item", "damaged_item"),
        ("broken", "damaged_item"),
        ("arrived damaged", "damaged_item"),
        ("late", "shipping_delay"),
        ("hasn't arrived", "shipping_delay"),
        ("wrong size", "wrong_item"),
        ("refund", "return_refund"),
        ("charged twice", "billing"),
        ("can't log in", "account"),
        ("other", "other"),
    ],
)
def test_category_synonyms_map_to_the_canonical_english_value(said, category):
    draft, [result] = apply(TicketDraft(), ProposedValues(category=said))

    assert result.accepted
    assert draft.category == category


def test_unknown_category_is_rejected_with_the_allowed_values():
    previous = TicketDraft(category="billing")

    draft, [result] = apply(previous, ProposedValues(category="my tent smells funny"))

    assert draft == previous
    assert not result.accepted
    assert result.reason_code == "unknown_value"
    assert result.hint is not None
    for allowed in ["shipping_delay", "damaged_item", "wrong_item", "return_refund", "billing"]:
        assert allowed in result.hint


@pytest.mark.parametrize(
    ("said", "urgency"),
    [
        ("high", "high"),
        ("asap", "high"),
        ("ASAP!", "high"),
        ("urgent", "high"),
        ("emergency", "critical"),
        ("no rush", "low"),
        ("normal", "medium"),
        # Hedged everyday phrasing (qwen3 passed "fairly urgent" through verbatim in TASK-003).
        ("fairly urgent", "high"),
        ("quite urgent", "high"),
        ("pretty urgent", "high"),
        ("somewhat urgent", "medium"),
        ("kind of urgent", "medium"),
        ("not very urgent", "low"),
        ("not that urgent", "low"),
    ],
)
def test_urgency_synonyms_map_to_the_fixed_scale(said, urgency):
    draft, [result] = apply(TicketDraft(), ProposedValues(urgency=said))

    assert result.accepted
    assert draft.urgency == urgency


def test_unknown_urgency_is_rejected_with_the_allowed_values():
    _, [result] = apply(TicketDraft(), ProposedValues(urgency="purple"))

    assert result.reason_code == "unknown_value"
    assert result.hint is not None
    assert all(level in result.hint for level in ["low", "medium", "high", "critical"])


@pytest.mark.parametrize(
    "description",
    [
        "The tent pole snapped the first time I set it up",
        "Package hasn't arrived",
        "  la mochila llegó rota, con la cremallera suelta  ",
    ],
)
def test_specific_description_is_stored_in_the_customers_own_words(description):
    draft, [result] = apply(TicketDraft(), ProposedValues(description=description))

    assert result.accepted
    assert draft.description == description.strip()


@pytest.mark.parametrize("vague", ["help", "I have a problem", "it's not working", "broken"])
def test_vague_description_is_rejected_with_a_hint_asking_for_details(vague):
    draft, [result] = apply(TicketDraft(), ProposedValues(description=vague))

    assert draft.description is None
    assert result.reason_code == "not_specific"
    assert result.hint is not None
    assert "what happened" in result.hint


@pytest.mark.parametrize(
    "only_an_order_number",
    [
        "My order is NG-123457",
        "my order number is n g four five six seven eight nine",
        "Order NG 123-456",
    ],
)
def test_description_that_only_gives_an_order_number_is_not_specific(only_an_order_number):
    """A small model may copy the order-number sentence into `description`; it says nothing
    about the problem."""
    draft, [result] = apply(TicketDraft(), ProposedValues(description=only_an_order_number))

    assert draft.description is None
    assert result.reason_code == "not_specific"


@pytest.mark.parametrize(
    ("said", "email"),
    [
        ("ana.silva@example.com", "ana.silva@example.com"),
        ("  Ana.Silva@Example.COM ", "ana.silva@example.com"),
        ("ana dot silva at example dot com", "ana.silva@example.com"),
    ],
)
def test_valid_contact_email_is_normalised(said, email):
    draft, [result] = apply(TicketDraft(), ProposedValues(contact_email=said))

    assert result.accepted
    assert draft.contact_email == email


@pytest.mark.parametrize("bad", ["ana.silva", "ana@", "@example.com", "ana@example", "a b@c.com"])
def test_malformed_contact_email_is_rejected_with_a_format_hint(bad):
    _, [result] = apply(TicketDraft(), ProposedValues(contact_email=bad))

    assert result.reason_code == "bad_format"
    assert result.hint is not None
    assert "@" in result.hint


def test_customer_name_is_trimmed_free_text():
    draft, [result] = apply(TicketDraft(), ProposedValues(customer_name="  Ana   Silva "))

    assert result.accepted
    assert draft.customer_name == "Ana Silva"


@pytest.mark.parametrize(
    ("field", "hint_mentions"),
    [
        ("order_number", "NG-"),
        ("category", "damaged_item"),
        ("urgency", "critical"),
        ("description", "what happened"),
        ("customer_name", "name"),
        ("contact_email", "@"),
    ],
)
def test_empty_value_is_rejected_with_that_fields_own_hint(field, hint_mentions):
    _, [result] = apply(TicketDraft(), ProposedValues.model_validate({field: "  "}))

    assert result.reason_code == "empty"
    assert result.hint is not None
    assert hint_mentions in result.hint


@pytest.mark.parametrize(
    "field",
    ["order_number", "category", "urgency", "description", "customer_name", "contact_email"],
)
def test_over_long_value_is_rejected_and_not_stored(field):
    draft, [result] = apply(TicketDraft(), ProposedValues.model_validate({field: "x " * 5000}))

    assert draft == TicketDraft()
    assert result.reason_code == "too_long"
    assert result.hint is not None
    assert "characters" in result.hint


def test_description_up_to_the_limit_is_kept_whole():
    long_story = ("The zip on my backpack broke on the second day of the hike. " * 40)[:2000]

    draft, [result] = apply(TicketDraft(), ProposedValues(description=long_story))

    assert result.accepted
    assert draft.description == long_story.strip()


def test_several_fields_in_one_proposal_are_each_validated_on_their_own():
    previous = TicketDraft(order_number="NG-111111")
    proposed = ProposedValues(
        order_number="ng 222222",  # a correction: the latest valid value wins
        category="arrived broken",
        urgency="purple",
        description="The stove's igniter doesn't spark at all",
    )

    draft, results = apply(previous, proposed)

    assert draft.order_number == "NG-222222"
    assert draft.category == "damaged_item"
    assert draft.urgency is None
    assert draft.description == "The stove's igniter doesn't spark at all"
    outcome = {r.field: (r.accepted, r.reason_code) for r in results}
    assert outcome == {
        "order_number": (True, None),
        "category": (True, None),
        "urgency": (False, "unknown_value"),
        "description": (True, None),
    }


@pytest.mark.parametrize(
    ("field", "said", "canonical"),
    [
        ("category", "roto", "damaged_item"),
        ("category", "quebrado", "damaged_item"),
        ("category", "atraso", "shipping_delay"),
        ("category", "reembolso", "return_refund"),
        ("urgency", "urgente", "high"),
        ("urgency", "emergência", "critical"),
    ],
)
def test_common_spanish_and_portuguese_words_map_to_the_english_enum(field, said, canonical):
    draft, [result] = apply(TicketDraft(), ProposedValues.model_validate({field: said}))

    assert result.accepted
    assert getattr(draft, field) == canonical


def test_ticket_is_built_only_from_a_draft_with_every_required_field():
    partial = TicketDraft(order_number="NG-123456", category="billing")

    with pytest.raises(IncompleteTicketError, match="description, urgency"):
        to_ticket(partial, "t-1")

    complete = TicketDraft(
        order_number="NG-123456",
        category="billing",
        description="Charged twice for one tent",
        urgency="medium",
        contact_email="a@b.co",
    )
    ticket = to_ticket(complete, "t-1")
    assert ticket.ticket_id == "t-1"
    assert (ticket.order_number, ticket.category, ticket.urgency) == (
        "NG-123456",
        "billing",
        "medium",
    )
    assert ticket.contact_email == "a@b.co"


# --- Spanish and Portuguese words (PRD 003): values stay the English enums ------------------------


@pytest.mark.parametrize(
    ("said", "category"),
    [
        ("llegó roto", "damaged_item"),
        ("dañado", "damaged_item"),
        ("defectuoso", "damaged_item"),
        ("chegou quebrado", "damaged_item"),
        ("quebrado", "damaged_item"),
        ("rasgado", "damaged_item"),
        ("no ha llegado", "shipping_delay"),
        ("retrasado", "shipping_delay"),
        ("não chegou", "shipping_delay"),
        ("atrasado", "shipping_delay"),
        ("talla equivocada", "wrong_item"),
        ("producto equivocado", "wrong_item"),
        ("tamanho errado", "wrong_item"),
        ("produto errado", "wrong_item"),
        ("devolución", "return_refund"),
        ("devolver", "return_refund"),
        ("cobro doble", "billing"),
        ("me cobraron dos veces", "billing"),
        ("cobrança duplicada", "billing"),
        ("factura", "billing"),
        ("contraseña", "account"),
        ("senha", "account"),
        ("artículo dañado", "damaged_item"),
        ("item danificado", "damaged_item"),
    ],
)
def test_spanish_and_portuguese_category_words_map_to_the_english_value(said, category):
    draft, [result] = apply(TicketDraft(), ProposedValues(category=said))

    assert result.accepted
    assert draft.category == category


@pytest.mark.parametrize(
    ("said", "urgency"),
    [
        ("baja", "low"),
        ("no es urgente", "low"),
        ("sin prisa", "low"),
        ("baixa", "low"),
        ("não é urgente", "low"),
        ("sem pressa", "low"),
        ("media", "medium"),
        ("média", "medium"),
        ("algo urgente", "medium"),
        ("alta", "high"),
        ("urgencia alta", "high"),
        ("urgência alta", "high"),
        ("bastante urgente", "high"),
        ("lo antes posible", "high"),
        ("o quanto antes", "high"),
        ("crítica", "critical"),
        ("muy urgente", "critical"),
        ("muito urgente", "critical"),
        ("emergência", "critical"),
    ],
)
def test_spanish_and_portuguese_urgency_words_map_to_the_fixed_scale(said, urgency):
    draft, [result] = apply(TicketDraft(), ProposedValues(urgency=said))

    assert result.accepted
    assert draft.urgency == urgency


@pytest.mark.parametrize(
    "vague",
    ["tengo un problema", "no funciona", "ayuda por favor", "tenho um problema", "não funciona"],
)
def test_a_vague_spanish_or_portuguese_description_is_rejected(vague):
    draft, [result] = apply(TicketDraft(), ProposedValues(description=vague))

    assert draft.description is None
    assert result.reason_code == "not_specific"


@pytest.mark.parametrize(("value", "label"), list(CATEGORY_LABELS.items()))
def test_the_english_read_back_wording_maps_back_to_its_category(value, label):
    assert normalise_category(label) == value
