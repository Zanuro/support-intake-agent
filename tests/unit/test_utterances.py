"""Deterministic intent checks: a clear yes (gates submit_ticket) and a plain goodbye."""

import pytest

from intake_agent.domain.utterances import is_clear_yes, is_farewell, is_plain_yes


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
