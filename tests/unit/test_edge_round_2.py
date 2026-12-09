"""Second round of edge cases through the local web API (TASK-075).

- Declining the offer of a person with more than a bare no ("no, just finish the ticket") went to
  the model, which ended the conversation as `cannot_provide`.
- A category given in answer to the urgency question ("item danificado") was trusted as an
  own-words urgency answer: the model's guess (high) was saved.
- A category and an urgency with nothing else ("artículo equivocado, sin prisa") was accepted as
  the description.
- "item danificado" flipped a Portuguese conversation back to English ("item" was an English
  marker); "vocês enviam…?" and "a lanterna chegou quebrada" were not recognised as Portuguese;
  French was answered in Spanish.
- A replayed /api/end after the ticket was submitted replaced the submitted conversation's memory
  note with an unfinished one.
- A description the model reworded was refused (rightly) and nothing was saved, so the customer
  was asked again and again."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.fields import FieldName, InvalidFieldValueError, normalise_description
from intake_agent.domain.handoff import review_answer
from intake_agent.domain.intake_state import ConversationStatus, IntakeState
from intake_agent.domain.language import Language, detect_language, next_language
from intake_agent.domain.memory import MemoryEntry
from intake_agent.domain.ticket import ProposedValues
from intake_agent.llm import FakeChatModel, ModelResponse, ToolCall
from intake_agent.memory.entries import Retention, with_note
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

SUMMARY = {"summary": "s", "key_points": ["k"], "customer_goal": "g", "next_action": "n"}


def runner(model):
    return SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(),
        clock=FakeClock(datetime(2026, 12, 9, 10, 0, tzinfo=UTC)),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[json.dumps(SUMMARY)] * 3), timeout_s=5.0),
    )


def update(**values):
    return ModelResponse(tool_calls=[ToolCall(name="update_ticket", arguments=values)])


# --- declining the offer of a person ---------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "no, just finish the ticket",
        "no thanks, let's continue",
        "no, sigamos con el ticket",
        "não, pode continuar",
        "nope, carry on",
    ],
)
def test_a_no_with_more_words_declines_the_offer(text):
    assert review_answer(text) is False


async def test_declining_the_offer_goes_back_to_the_ticket():
    model = FakeChatModel([update(order_number="NG-918571")] + [ModelResponse(text="ok")] * 4)
    channel = ScriptedChannel(
        [
            "Order NG-918571, this is the third time I write, this is useless!!",
            "no, just finish the ticket",
        ]
    )

    record = await runner(model).run(channel)

    assert record.close_reason != "cannot_provide"
    assert "what went wrong" in channel.sent[-2].casefold() or "happened" in channel.sent[-2]


# --- a category answer to the urgency question ------------------------------------------------


def test_a_category_given_for_the_urgency_question_is_no_urgency_answer():
    state = IntakeState().begin_turn("meu pedido NG-197758 veio com o fogareiro amassado")
    state, _ = state.update(
        ProposedValues(order_number="NG-197758", description="veio com o fogareiro amassado")
    )
    asked = "Obrigado por reportar o problema. Pode me dizer como de urgente é essa situação?"
    state = state.end_turn(call_cap_hit=False).begin_turn("item danificado", last_reply=asked)
    assert state.asked is FieldName.URGENCY

    state, results = state.update(ProposedValues(category="damaged_item", urgency="high"))

    assert {r.field: r.accepted for r in results} == {
        FieldName.CATEGORY: True,
        FieldName.URGENCY: False,
    }
    assert not state.urgency_in_own_words


def test_an_own_words_urgency_answer_with_a_category_is_still_trusted():
    state = IntakeState().begin_turn("order NG-197758: the stove arrived dented")
    state, _ = state.update(
        ProposedValues(order_number="NG-197758", description="the stove arrived dented")
    )
    state = state.end_turn(call_cap_hit=False).begin_turn("it's damaged and I need it for my trip")

    _, results = state.update(ProposedValues(category="damaged_item", urgency="high"))

    assert all(r.accepted for r in results)


# --- a description made only of a category and an urgency --------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "artículo equivocado, sin prisa",
        "damaged item, medium",
        "wrong item, low urgency",
        "item danificado, urgência alta",
    ],
)
def test_a_category_and_urgency_alone_is_no_description(text):
    with pytest.raises(InvalidFieldValueError):
        normalise_description(text)


@pytest.mark.parametrize(
    "text",
    [
        "my stove is broken",
        "la mochila llegó rota",
        "the tent arrived damaged, high urgency",
        "me llegó una chaqueta de otra talla",
        "I was charged twice",
        "my order never arrived",
    ],
)
def test_a_real_description_with_category_words_is_kept(text):
    assert normalise_description(text) == text


# --- languages ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Oi, vocês enviam para Portugal?",
        "ok. pedido NG-574628, a lanterna chegou quebrada, item danificado",
    ],
)
def test_portuguese_turns_are_recognised(text):
    assert detect_language(text) is Language.PT


def test_item_danificado_keeps_a_portuguese_conversation_in_portuguese():
    assert next_language("pt", "item danificado, urgência alta") is Language.PT


def test_french_is_not_taken_for_spanish():
    french = (
        "Bonjour, ma commande NG-957080: la tente est arrivée déchirée. Article endommagé, "
        "urgence moyenne."
    )
    assert detect_language(french) is None
    assert next_language("en", french) is Language.EN


# --- memory: a submitted conversation's note is never replaced by an unfinished one ------------


def _note(ticket_id, closed_at, status):
    return MemoryEntry(
        conversation_id="c1",
        closed_at=closed_at,
        status=status,
        ticket_id=ticket_id,
        category="damaged_item",
    )


def test_a_replayed_close_never_replaces_the_submitted_note():
    at = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    submitted = _note("TKT-FV8XV7", at, ConversationStatus.COMPLETE)
    replayed = _note(None, at + timedelta(seconds=5), ConversationStatus.ABANDONED)

    notes = with_note([submitted], replayed, Retention())

    assert notes == [submitted]


# --- a reworded description: code saves the customer's own words -------------------------------


def test_a_reworded_description_is_saved_in_the_customers_words():
    said = "hola, my order NG-529988 llegó con el pole roto, es damaged item"
    state = IntakeState().begin_turn(said)
    state, results = state.update(
        ProposedValues(order_number="NG-529988", description="el pole está roto")
    )
    assert not next(r for r in results if r.field is FieldName.DESCRIPTION).accepted

    state, saved = state.save_stated_values()

    assert state.draft.description == said
    assert any(r.field is FieldName.DESCRIPTION and r.accepted for r in saved)


def test_no_description_is_taken_from_a_message_the_model_did_not_describe_from():
    state = IntakeState().begin_turn("hola, my order NG-529988 llegó con el pole roto")
    state, _ = state.update(ProposedValues(order_number="NG-529988"))

    state, saved = state.save_stated_values()

    assert state.draft.description is None
    assert not any(r.field is FieldName.DESCRIPTION for r in saved)


def test_a_rewording_of_an_earlier_message_saves_nothing_from_this_one():
    state = IntakeState().begin_turn("order NG-529988")
    state, _ = state.update(ProposedValues(order_number="NG-529988"))
    state = state.end_turn(call_cap_hit=False).begin_turn("yes that's right, thanks a lot")
    state, _ = state.update(ProposedValues(description="the tent pole snapped in the wind"))

    state, saved = state.save_stated_values()

    assert state.draft.description is None
    assert not any(r.field is FieldName.DESCRIPTION for r in saved)
