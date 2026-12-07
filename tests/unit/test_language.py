"""The conversation language: a deterministic guess per customer turn, sticky when unsure."""

import pytest

from intake_agent.domain.language import detect_language, next_language, turn_language


@pytest.mark.parametrize(
    ("said", "language"),
    [
        ("Hi, my order number is NG-482913.", "en"),
        ("The camping stove I received leaks gas at the valve", "en"),
        ("It's high urgency.", "en"),
        ("Hola, mi número de pedido es NG-482913.", "es"),
        ("La estufa de camping que recibí pierde gas por la válvula", "es"),
        ("Es bastante urgente, lo necesito para el viernes", "es"),
        ("Las botas llegaron rotas", "es"),
        ("¿Cuándo me van a contestar?", "es"),
        ("Olá, o número do meu pedido é NG-482913.", "pt"),
        ("O fogareiro que recebi está vazando gás na válvula", "pt"),
        ("É muito urgente, preciso dele até sexta", "pt"),
        ("A barraca chegou rasgada", "pt"),
        ("Não chegou ainda", "pt"),
        ("ola, o numero do meu pedido e NG-482913", "pt"),  # typed without accents
        ("hola, mi numero de pedido es NG-482913", "es"),
    ],
)
def test_a_clear_sentence_is_detected(said, language):
    assert detect_language(said) == language


@pytest.mark.parametrize(
    "said",
    ["ok", "NG-123456", "ng 482913", "sí", "sim", "yes", "alta", "urgente", "Dana Whitfield", ""],
)
def test_a_short_or_id_only_turn_is_not_sure(said):
    assert detect_language(said) is None


def test_an_unsure_turn_keeps_the_current_language():
    assert next_language("es", "ok") == "es"
    assert next_language("pt", "NG-482913") == "pt"
    assert next_language("es", "sí") == "es"


def test_a_clear_turn_switches_the_language():
    assert next_language("en", "Hola, mi pedido llegó roto") == "es"
    assert next_language("es", "Sorry, I'll write in English: the tent is torn") == "en"


def test_voice_uses_the_recognised_language_on_a_turn_with_enough_words():
    assert next_language("en", "mi pedido NG-482913", heard_as="es") == "es"
    assert next_language("en", "o pedido NG-482913", heard_as="pt") == "pt"


def test_voice_ignores_the_recognised_language_on_a_short_turn():
    assert next_language("es", "ok", heard_as="en") == "es"
    assert next_language("pt", "NG-482913", heard_as="es") == "pt"


def test_an_unsupported_recognised_language_keeps_the_text_decision():
    assert next_language("en", "c'est cassé", heard_as="fr") == "en"
    assert next_language("en", "Hola, mi pedido llegó roto", heard_as="fr") == "es"


def test_a_turn_shows_the_recognised_language_or_the_detected_one_or_none():
    assert turn_language("mi pedido NG-482913", heard_as="es") == "es"
    assert turn_language("ok", heard_as="en") is None
    assert turn_language("Hola, mi pedido llegó roto") == "es"


def test_email_address_does_not_vote_for_language():
    assert detect_language("NG-123456 my.order.is.broken@example.com") is None
