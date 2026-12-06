"""Email addresses said aloud (TASK-032): the forms Whisper writes for a spoken or spelled address,
in English, Spanish and Portuguese, become the written address; ambiguous ones are re-asked."""

import pytest

from intake_agent.domain.fields import (
    InvalidFieldValueError,
    ReasonCode,
    check_email_heard,
    normalise_contact_email,
    spoken_email,
)


@pytest.mark.parametrize(
    ("said", "email"),
    [
        ("dana at example dot com", "dana@example.com"),
        ("d a n a dot smith at example dot com", "dana.smith@example.com"),
        # Whisper writes spelled letters with hyphens or commas, and some parts as written
        ("D-A-N-A dot W-H-I-T-F-I-E-L-D at example dot com", "dana.whitfield@example.com"),
        ("D, A, N, A at example.com.", "dana@example.com"),
        ("d-a-n-a-dot-w-h-i-t-f-i-e-l-d at example.com", "dana.whitfield@example.com"),
        ("Dana.Whitfield at example.com", "dana.whitfield@example.com"),
        ("ana underscore b at example dot com", "ana_b@example.com"),
        ("ana dash b at example dot com", "ana-b@example.com"),
        ("dana five at example dot com", "dana5@example.com"),
        ("d a n a four two at example dot com", "dana42@example.com"),
        ("dana 42 at example dot org", "dana42@example.org"),
        # Spanish
        ("ana arroba ejemplo punto com", "ana@ejemplo.com"),
        ("maria guion bajo lopez arroba correo punto es", "maria_lopez@correo.es"),
        ("maría guión bajo lópez arroba correo punto es", "maria_lopez@correo.es"),
        ("ana guion b arroba ejemplo punto com", "ana-b@ejemplo.com"),
        ("a n a tres arroba ejemplo punto com", "ana3@ejemplo.com"),
        # Portuguese
        ("joao ponto silva arroba exemplo ponto com ponto br", "joao.silva@exemplo.com.br"),
        ("ana hífen b arroba exemplo ponto com", "ana-b@exemplo.com"),
        ("ana dois arroba exemplo ponto com", "ana2@exemplo.com"),
    ],
)
def test_a_spoken_or_spelled_email_becomes_the_written_address(said, email):
    assert normalise_contact_email(said) == email


@pytest.mark.parametrize(
    "said",
    [
        "dana smith at example dot com",  # dana.smith or danasmith? Ask, don't guess
        "my email is dana at example dot com",  # the value only, never the sentence around it
        "dana at at example dot com",
        "dana dot com",
    ],
)
def test_an_ambiguous_or_incomplete_spoken_email_is_rejected_with_the_hint(said):
    with pytest.raises(InvalidFieldValueError) as raised:
        normalise_contact_email(said)

    assert raised.value.reason_code is ReasonCode.BAD_FORMAT


def test_a_typed_address_is_kept_as_written_even_with_number_words():
    assert normalise_contact_email("one.two@example.com") == "one.two@example.com"


def test_spoken_email_keeps_the_words_around_the_address_apart():
    heard = "Your email address is D-A-N-A dot W-H-I-T-F-I-E-L-D at example dot com. Right?"

    assert spoken_email(heard) == "your email address is dana.whitfield@example.com right"


@pytest.mark.parametrize(
    ("value", "heard"),
    [
        ("dana.smith@example.com", "sure, it's d a n a dot smith at example dot com"),
        ("dana.smith@example.com", "It's d-a-n-a dot smith at example dot com"),
        ("dana.whitfield@example.com", "D-A-N-A dot W-H-I-T-F-I-E-L-D at example dot com"),
        ("ana@ejemplo.com", "mi correo es ana arroba ejemplo punto com"),
        ("dana5@example.com", "it is dana five at example dot com"),
    ],
)
def test_a_spoken_email_counts_as_heard_from_the_customer(value, heard):
    check_email_heard(value, heard)  # does not raise


def test_an_email_whose_letters_were_never_said_is_not_heard():
    with pytest.raises(InvalidFieldValueError) as raised:
        check_email_heard("dana.smith@example.com", "d a n a at example dot com")

    assert raised.value.reason_code is ReasonCode.NOT_FROM_CUSTOMER
