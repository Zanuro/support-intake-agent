"""Deterministic intent checks: a clear yes (gates submit_ticket) and a plain goodbye."""

import pytest

from intake_agent.domain.utterances import is_clear_yes, is_farewell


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
