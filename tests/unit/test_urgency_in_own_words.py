"""TASK-056: the urgency the model reads from the customer's answer to the urgency question.

Measured on 36 independently written conversations on qwen3:8b: the model proposed the level a
person would record for "I need it before my trip on Saturday" (high), "sin apuro, no es nada
grave" (low) or "não é urgente não, mas também não queria esperar um mês" (medium), and code
refused it `not_stated` because the words weren't in its phrase table. Only 10 of 29 stated
urgencies ended in the ticket. Code still refuses a guess when the customer didn't answer."""

import pytest

from intake_agent.domain.fields import Category, FieldName
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.ticket import ProposedValues, TicketDraft
from intake_agent.domain.utterances import gives_an_answer

ONLY_URGENCY_MISSING = TicketDraft(
    order_number="NG-583201",
    description="my tent poles arrived snapped in half",
    category=Category.DAMAGED_ITEM,
)
CATEGORY_AND_URGENCY_MISSING = TicketDraft(
    order_number="NG-651730", description="los bastones de trekking vinieron doblados"
)


@pytest.mark.parametrize(
    "said",
    [
        "I need it before my trip on Saturday",
        "I'd say like 8 out of 10",
        "more than medium but not an emergency",
        "sin apuro, no es nada grave",
        "pues normalito... bueno no, es más urgente de lo que pensaba, me voy al Pirineo el sábado",
        "é pra ontem, viajo sábado pra serra",
        "não é urgente não, mas também não queria esperar um mês",
        "uns 7 de 10",
        "vale. sin apuro, no es nada grave",
    ],
)
def test_an_answer_in_the_customers_own_words_counts(said):
    assert gives_an_answer(said)


@pytest.mark.parametrize(
    "said",
    [
        "idk, you decide",
        "whatever's normal i guess",
        "hmm hard to say honestly",
        "ni idea, tú decide",
        "da igual, lo que veas",
        "sei lá, vc que sabe",
        "tanto faz",
        "sí, todo bien",
        "isso mesmo",
        "yes",
        "no",
        "thanks",
        "gracias",
        "how long do refunds usually take?",
        "¿qué tiempo hace por allá?",
        "NG-482037",
        "",
        # held-out set 2 (TASK-056): a deferral, and a question with words after it
        "how urgent... depends on a few things, I'd have to look at my calendar",
        "¿y ustedes hacen envíos a Ushuaia? para una próxima compra",
        "depende, tengo que ver cuándo viajo",
        "é urgente? hmm deixa eu ver",
        # TASK-063: "I couldn't tell you" read as an answer, and the retry then made the model
        # pick a level the customer never gave
        "No sabría decirle",
        "no lo sé la verdad",
        "não saberia dizer",
        "I couldn't tell you",
        "can't really say",
        "I wouldn't know",
    ],
)
def test_no_answer_deferral_yes_or_another_detail_does_not_count(said):
    assert not gives_an_answer(said)


def asked_urgency(draft, said):
    return IntakeState(draft=draft).begin_turn(said)


@pytest.mark.parametrize(
    ("said", "level"),
    [
        ("I need it before my trip on Saturday", "high"),
        ("sin apuro, no es nada grave", "low"),
        ("não é urgente não, mas também não queria esperar um mês", "medium"),
        ("meio urgente", "medium"),  # the table reads "urgente" as high
        ("é mais que médio mas não é emergência", "high"),
    ],
)
def test_the_models_level_for_an_answer_to_the_urgency_question_is_accepted(said, level):
    state, [result] = asked_urgency(ONLY_URGENCY_MISSING, said).update(
        ProposedValues(urgency=level)
    )

    assert result.accepted, result.reason_code
    assert state.draft.urgency == level


@pytest.mark.parametrize(
    ("said", "model_level", "read_by_code"),
    [  # urgency_answers regression on qwen3:8b: the model's level overrode a plain answer
        ("puede esperar", "medium", "low"),
        ("muy alta", "critical", "high"),
        ("not so urgent", "medium", "low"),
    ],
)
def test_a_short_answer_code_reads_as_one_level_keeps_that_level(said, model_level, read_by_code):
    state = asked_urgency(ONLY_URGENCY_MISSING, said)

    _, [wrong] = state.update(ProposedValues(urgency=model_level))
    right_state, [right] = state.update(ProposedValues(urgency=read_by_code))

    assert not wrong.accepted and wrong.reason_code == "not_stated"
    assert right.accepted and right_state.draft.urgency == read_by_code


def test_it_also_counts_when_category_and_urgency_were_both_still_missing():
    state = asked_urgency(
        CATEGORY_AND_URGENCY_MISSING, "como un 8 de 10, los necesito para una excursión"
    )

    _, [result] = state.update(ProposedValues(urgency="high"))

    assert result.accepted


@pytest.mark.parametrize(
    "said", ["idk, you decide", "tanto faz", "sí", "how long do refunds take?"]
)
def test_a_level_for_no_real_answer_is_still_refused(said):
    _, [result] = asked_urgency(ONLY_URGENCY_MISSING, said).update(ProposedValues(urgency="medium"))

    assert not result.accepted and result.reason_code == "not_stated"


def test_a_guess_from_the_problem_alone_is_still_refused_before_urgency_is_asked():
    """TASK-031: "I want my money back" → high was a guess, not an answer."""
    state = IntakeState().begin_turn("I want my money back for NG-123456, the boots are too small")

    _, results = state.update(ProposedValues(urgency="high"))

    assert [r.reason_code for r in results if r.field == FieldName.URGENCY] == ["not_stated"]


def test_an_answer_about_the_category_is_not_read_as_an_urgency():
    state = asked_urgency(CATEGORY_AND_URGENCY_MISSING, "they arrived damaged")

    _, results = state.update(ProposedValues(urgency="high"))

    assert [r.reason_code for r in results] == ["not_stated"]


@pytest.mark.parametrize(
    ("said", "level"),
    [
        ("meio urgente", "medium"),
        ("medio urgente", "medium"),
        ("a bit urgent", "medium"),
        ("un poco urgente", "medium"),
        ("no tan urgente", "low"),
        ("não tão urgente", "low"),
        ("sin apuro", "low"),
    ],
)
def test_the_backstop_table_reads_softened_urgency_words_as_a_person_would(said, level):
    from intake_agent.domain.fields import _URGENCY_SYNONYMS, phrase_key, stated_members

    assert stated_members(phrase_key(said), _URGENCY_SYNONYMS) == {level}


@pytest.mark.parametrize(
    "said",
    [
        "how urgent... depends on a few things, I'd have to look at my calendar",
        "¿qué tan urgente? no sé todavía",
        "quão urgente? deixa eu pensar",
    ],
)
def test_echoing_the_question_how_urgent_states_no_level(said):
    """Held-out set 2 (TASK-056): the table read "how urgent" as high."""
    _, [result] = asked_urgency(ONLY_URGENCY_MISSING, said).update(ProposedValues(urgency="high"))

    assert not result.accepted and result.reason_code == "not_stated"


def test_a_level_said_after_echoing_the_question_still_counts():
    state = asked_urgency(ONLY_URGENCY_MISSING, "how urgent? it's urgent, it's for Saturday")

    _, [result] = state.update(ProposedValues(urgency="high"))

    assert result.accepted
