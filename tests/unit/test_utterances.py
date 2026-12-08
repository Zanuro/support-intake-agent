"""Deterministic intent checks: a clear yes (gates submit_ticket) and a plain goodbye."""

import pytest

from intake_agent.domain.utterances import (
    asks_about_intake,
    asks_small_talk,
    is_clear_yes,
    is_farewell,
    is_plain_yes,
    same_issue_answer,
    stated_category,
    stated_email,
    stated_urgency,
    stated_values,
)


@pytest.mark.parametrize(
    "said",
    [
        "yes",
        "Yes, that's right",
        "correct",
        "Yep, all good",
        "OK go ahead",
        "go ahead",
        "Sí, correcto",
        "sim",
    ],
)
def test_clear_yes(said):
    assert is_clear_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "no",
        "No, wait",
        "Yes but the urgency is low",
        "That's not right",
        "actually it's NG-654321",
        "hmm",
        "what happens next?",
        "",
    ],
)
def test_not_a_clear_yes(said):
    assert not is_clear_yes(said)


@pytest.mark.parametrize(
    "said", ["bye", "Bye!", "ok bye", "Thanks, goodbye", "bye bye", "bye for now", "adiós", "tchau"]
)
def test_plain_goodbye(said):
    assert is_farewell(said)


@pytest.mark.parametrize(
    "said",
    [
        "No wait, before you say bye, my order is NG-123456",
        "my headlamp says goodbye after five minutes",
        "thanks",
        "",
    ],
)
def test_not_a_plain_goodbye(said):
    assert not is_farewell(said)


@pytest.mark.parametrize(
    "said", ["Yes, correct.", "yes that's right", "great, thanks", "Sí, correcto"]
)
def test_a_short_clear_yes_is_a_plain_yes(said):
    assert is_plain_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "Yes, and my email is ana at mail dot com, please add it",  # carries a value
        "No, wait",
        "Yes but the urgency is low",
    ],
)
def test_a_long_or_doubtful_answer_is_not_a_plain_yes(said):
    assert not is_plain_yes(said)


# --- Spanish and Portuguese answers (PRD 003) ----------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "sí, está bien",
        "Sí, todo correcto",
        "de acuerdo",
        "perfecto, envíalo",
        "adelante",
        "isso mesmo",
        "tudo certo",
        "pode enviar",
        "sim, está correto",
        "perfeito",
        "exato",
    ],
)
def test_a_spanish_or_portuguese_yes_is_a_plain_yes(said):
    assert is_plain_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "sí, pero la urgencia es baja",
        "espera, el pedido está mal",
        "no, cambia la urgencia",
        "não, espera",
        "sim, mas a urgência é baixa",
        "está errado",
    ],
)
def test_a_doubtful_spanish_or_portuguese_answer_is_not_a_yes(said):
    assert not is_clear_yes(said)


@pytest.mark.parametrize(
    "said", ["adiós", "Gracias, adiós", "hasta luego", "chao", "tchau", "obrigado, tchau", "adeus"]
)
def test_a_spanish_or_portuguese_goodbye(said):
    assert is_farewell(said)


@pytest.mark.parametrize("said", ["desde luego", "gracias", "obrigado"])
def test_not_a_spanish_or_portuguese_goodbye(said):
    assert not is_farewell(said)


@pytest.mark.parametrize(
    "said", ["¿Me puede enviar una copia?", "Você pode enviar uma cópia?", "ok, can you send it?"]
)
def test_a_question_is_never_a_clear_yes(said):
    """'enviar' / 'pode' confirm in "pode enviar", but a question asks for something else."""
    assert not is_clear_yes(said)


@pytest.mark.parametrize(
    ("answer", "same"),
    [
        ("Yes, it's the same issue.", True),
        ("yes", True),
        ("Same problem, the pole is still broken", True),
        ("It's still not fixed", True),
        ("Sí, es el mismo problema otra vez", True),
        ("Sim, é o mesmo problema", True),
        ("No, it's something new", False),
        ("No", False),
        ("Not the same, a different item this time", False),
        ("It's another problem: the stove leaks", False),
        ("No, es otro problema", False),
        ("Não, é um problema novo", False),
        ("The stove leaks gas at the valve", None),
        ("What do you mean?", None),
        # TASK-061: a negation elsewhere in the message ("still not fixed") isn't a "not the same"
        ("Yes, the same issue, the zipper still is not fixed", True),
        ("same one, still not fixed", True),
        ("sí, el mismo problema, todavía no está arreglado", True),
        ("é o mesmo, ainda não resolveram", True),
        ("it's not the same problem", False),
        ("no es el mismo, ahora es otra cosa", False),
        ("não é o mesmo", False),
        ("isnt the same thing", False),
        ("no, don't continue that one", False),
    ],
)
def test_the_answer_to_same_issue_or_new_is_read_by_code(answer, same):
    assert same_issue_answer(answer) is same


# --- An explicit urgency correction, read by code (TASK-025) ------------------------------


@pytest.mark.parametrize(
    ("said", "urgency"),
    [
        ("Actually, the urgency is high, not medium.", "high"),
        ("The urgency is medium.", "medium"),
        ("urgency: critical", "critical"),
        ("Change the urgency to low please", "low"),
        ("no, the priority should be high", "high"),
        ("La urgencia es alta, no media.", "high"),
        ("A urgência é baixa.", "low"),
        ("a prioridade é crítica", "critical"),
    ],
)
def test_an_explicit_urgency_is_read(said, urgency):
    assert stated_urgency(said) == urgency


@pytest.mark.parametrize(
    "said",
    [
        "It's high.",  # no field named: left to the model
        "Is the urgency high?",  # a question
        "urgency high or medium, not sure",  # two levels
        "the urgency is not medium",  # only a negated level
        "The zipper broke, high quality bag",  # no field named
        "yes",
    ],
)
def test_anything_else_is_not_an_urgency_correction(said):
    assert stated_urgency(said) is None


# --- An explicit category correction, read by code (TASK-031) -----------------------------


@pytest.mark.parametrize(
    ("said", "category"),
    [
        ("The category is a wrong item, not a damaged item.", "wrong_item"),
        ("It's a wrong item, not a damaged item, that's the kind of problem.", "wrong_item"),
        ("Actually the kind of problem is a shipping delay", "shipping_delay"),
        ("change the category to billing please", "billing"),
        ("The type of problem should be return or refund", "return_refund"),
        ("category: damaged item", "damaged_item"),
        ("La categoría es artículo equivocado, no artículo dañado.", "wrong_item"),
        ("El tipo de problema es un retraso en el envío", "shipping_delay"),
        ("A categoria é item errado, não item danificado.", "wrong_item"),
        ("o tipo de problema é cobrança", "billing"),
    ],
)
def test_an_explicit_category_is_read(said, category):
    assert stated_category(said) == category


@pytest.mark.parametrize(
    "said",
    [
        "It's a wrong item.",  # no field named: left to the model
        "Is the category a wrong item?",  # a question
        "the category is billing or a refund, not sure",  # two categories
        "the category is not a damaged item",  # only a negated category
        "The kind of problem? I don't know",  # a question, no category
        "the category is fine",  # no category phrase
        "yes",
    ],
)
def test_anything_else_is_not_a_category_correction(said):
    assert stated_category(said) is None


def test_every_explicitly_stated_value_is_collected_by_field():
    said = "The category is a wrong item and the urgency is high."

    assert stated_values(said) == {"category": "wrong_item", "urgency": "high"}
    assert stated_values("yes, that's right") == {}


# --- An email given in the same message (TASK-031: "yes, and my email is …") ---------------


@pytest.mark.parametrize(
    ("said", "email"),
    [
        ("Yes, and my email is dana@example.com", "dana@example.com"),
        (
            "yes. You can reach me at Dana.Whitfield@Example.com, thanks",
            "dana.whitfield@example.com",
        ),
        ("sí, y mi correo es ana.silva@example.com", "ana.silva@example.com"),
    ],
)
def test_an_email_in_the_message_is_read(said, email):
    assert stated_email(said) == email


@pytest.mark.parametrize(
    "said",
    [
        "yes, that's right",
        "use a@example.com or b@example.com",  # two addresses: left to the model
        "is it dana@example.com?",  # a question
        "my email is dana at example",  # not a whole address
        "reach me at ana dot silva at example dot com",  # spoken: left to the model
    ],
)
def test_anything_else_gives_no_email(said):
    assert stated_email(said) is None


def test_a_stated_email_is_one_of_the_stated_values():
    assert stated_values("Yes, and my email is dana@example.com") == {
        "contact_email": "dana@example.com"
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Meu pedido é ene gê quatro oito dois nove um três", "NG-482913"),
        ("Mi pedido es ene ge cuatro ocho dos nueve uno tres", "NG-482913"),
        ("N G 4 8 2 9 1 3 7", None),
        ("NG-482913 or ene ge uno dos tres cuatro cinco seis", None),
        ("¿Es ene ge uno dos tres cuatro cinco seis?", None),
        ("Call 123456", None),
        ("My order is NG-123456X", None),
        ("Wrong suffix NG123456abc", None),
    ],
)
def test_missing_order_recovery_requires_one_complete_prefixed_number(text, expected):
    assert stated_values(text).get("order_number") == expected


@pytest.mark.parametrize(
    ("text", "field", "expected"),
    [
        ("Meu pedido é NG-264810 e a mochila chegou quebrada.", "category", "damaged_item"),
        ("La tienda llegó rota.", "category", "damaged_item"),
        (
            "Meu e-mail é ana ponto silva arroba example ponto com",
            "contact_email",
            "ana.silva@example.com",
        ),
    ],
)
def test_missing_values_explicitly_described_in_the_customers_language(text, field, expected):
    from intake_agent.domain.intake_state import IntakeState

    state, _ = IntakeState().begin_turn(text).save_stated_values()
    assert getattr(state.draft, field) == expected


@pytest.mark.parametrize("text", ["La tienda no llegó rota.", "A mochila não chegou quebrada."])
def test_a_negated_arrival_condition_does_not_set_a_category(text):
    from intake_agent.domain.intake_state import IntakeState

    state, _ = IntakeState().begin_turn(text).save_stated_values()
    assert state.draft.category is None


@pytest.mark.parametrize(
    ("text", "field", "expected"),
    [
        ("No es muy urgente, cuando puedan.", "urgency", "low"),
        ("É mais ou menos urgente, não é uma emergência.", "urgency", "medium"),
        ("¡Es una emergencia, la estufa tiene una fuga!", "urgency", "critical"),
        ("La urgencia es baja.", "urgency", "low"),
        ("A fivela da mochila quebrou na primeira trilha.", "category", "damaged_item"),
        ("Para o pedido anterior, é um item danificado.", "category", "damaged_item"),
        ("A fivela da mochila não quebrou.", "category", None),
        ("¿Es una emergencia?", "urgency", None),
    ],
)
def test_recover_clear_multilingual_fields_before_confirmation(text, field, expected):
    from intake_agent.domain.intake_state import IntakeState

    state, _ = IntakeState().begin_turn(text).save_stated_values()
    assert getattr(state.draft, field) == expected


def test_vague_order_problem_cannot_be_classified_by_a_model_guess():
    from intake_agent.domain.intake_state import IntakeState
    from intake_agent.domain.ticket import ProposedValues

    state = IntakeState().begin_turn("Hola, tengo un problema con mi pedido.")
    state, results = state.update(ProposedValues(category="return_refund"))
    assert not results[0].accepted and state.draft.category is None


@pytest.mark.parametrize("text", ["No es una emergencia.", "Não é uma emergência."])
def test_a_negated_emergency_is_not_evidence_for_critical_urgency(text):
    from intake_agent.domain.intake_state import IntakeState
    from intake_agent.domain.ticket import ProposedValues

    state, _ = IntakeState().begin_turn(text).update(ProposedValues(urgency="critical"))
    assert state.draft.urgency is None


@pytest.mark.parametrize(
    ("said", "category"),
    [
        ("Para este pedido, é um item danificado.", "damaged_item"),
        ("En realidad, es un producto equivocado.", "wrong_item"),
    ],
)
def test_explicit_category_corrects_an_earlier_classification_before_readback(said, category):
    from intake_agent.domain.intake_state import IntakeState
    from intake_agent.domain.ticket import TicketDraft

    state = IntakeState(draft=TicketDraft(category="return_refund"))
    state, _ = state.begin_turn(said).save_stated_values()
    assert state.draft.category == category


@pytest.mark.parametrize("said", ["dale", "Dale, envíalo", "así es", "Así es, todo bien", "eso es"])
def test_everyday_spanish_confirmations_are_a_clear_yes(said):
    """TASK-050: "dale" and "así es" are common ways to say yes in Spanish."""
    assert is_clear_yes(said)


@pytest.mark.parametrize(
    "said", ["así que el pedido es otro", "eso es incorrecto", "dale, pero cambia la urgencia"]
)
def test_the_new_yes_words_do_not_confirm_a_change_or_a_doubt(said):
    assert not is_clear_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "¿qué opción de urgencia?",
        "¿Qué opciones de urgencia hay?",
        "what urgency options are there?",
        "qual categoria você registrou?",
        "¿qué categoría pusiste?",
        "what priority did you put?",
        "Why do you need my order number?",
        "¿Para qué necesita mi número de pedido?",
        "¿Por qué necesitas mi correo?",
        "Por que você precisa do meu e-mail?",
    ],
)
def test_a_question_about_the_tickets_own_fields_is_about_the_intake(said):
    assert asks_about_intake(said)


@pytest.mark.parametrize(
    "said",
    ["Is there a loyalty program?", "¿Cuánto tarda un reembolso?", "Vocês fazem troca de tamanho?"],
)
def test_a_shop_policy_question_is_not_about_the_intake(said):
    assert not asks_about_intake(said)


@pytest.mark.parametrize(
    "said",
    [
        "Hola, ¿qué tal estás?",
        "¿Cómo está usted?",
        "How are you doing today?",
        "Hi! How's it going?",
        "What's the weather like today?",
        "Are you a bot?",
        "¿Eres un robot?",
        "Tudo bem?",
        "Oi, como vai você?",
        "Você é um robô?",
        "¿Qué tiempo hace hoy?",
        "What's the weather like this weekend?",
        "¿Qué tiempo hace hoy en Madrid?",
        "Como está o tempo em Lisboa?",
    ],
)
def test_a_social_question_is_small_talk(said):
    assert asks_small_talk(said)


@pytest.mark.parametrize(
    "said",
    [
        "¿Cómo está mi pedido?",  # "cómo está" about the order
        "Hola, ¿cuánto tarda un reembolso?",  # a greeting, then a policy question
        "Hi, how long do refunds take?",
        "How are you going to fix my broken tent?",
        "¿Qué tal la garantía de las botas?",
        "Is there a loyalty program?",
        "Hola, qué tal",  # no question: no policy guard to keep out of the way
        "How are you? My order NG-123456 arrived broken.",  # the ticket comes with it
    ],
)
def test_a_question_about_the_shop_or_the_order_is_not_small_talk(said):
    assert not asks_small_talk(said)
