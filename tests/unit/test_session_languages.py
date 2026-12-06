"""A conversation in Spanish or Portuguese (PRD 003): replies follow the customer's language, the
ticket stays canonical, the record says which language was used."""

from datetime import UTC, datetime

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel, Utterance
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.record import ChannelKind, Speaker, SttInfo
from intake_agent.llm import FakeChatModel
from intake_agent.session import GREETING, SessionRunner
from intake_agent.storage import InMemoryConversationRepository, StorageError

START = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
SPANISH_DESCRIPTION = "El palo de la tienda se rompió la primera vez que la monté"
# Answers to the unscripted Fake (one field per turn, then the yes to the read-back).
SPANISH = ["NG-123456", SPANISH_DESCRIPTION, "roto", "urgente", "sí"]
PORTUGUESE = [
    "NG-123456",
    "A barraca chegou rasgada e o zíper quebrou",
    "quebrado",
    "muito urgente",
    "isso mesmo",
]


def make_runner(repository=None, fallback=None):
    return SessionRunner(
        agent=IntakeAgent(FakeChatModel()),
        repository=repository or InMemoryConversationRepository(),
        clock=FakeClock(START),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(), timeout_s=5.0),
        fallback_repository=fallback,
    )


def agent_lines(record):
    return [turn.text for turn in record.turns if turn.role is Speaker.AGENT]


async def test_a_spanish_conversation_is_read_back_and_closed_in_spanish_with_a_canonical_ticket():
    channel = ScriptedChannel(SPANISH)

    record = await make_runner().run(channel)

    assert record.status == "complete"
    assert record.language == "es"
    lines = agent_lines(record)
    assert lines[0] == GREETING  # English until the customer shows another language
    assert lines[-2].startswith("Le leo su ticket. Pedido NG-123456.")
    assert "un artículo dañado, con urgencia alta" in lines[-2]
    assert lines[-1].startswith("Gracias, su ticket está enviado.")
    assert "T K T, 1" in lines[-1]
    assert record.ticket is not None
    assert record.ticket.model_dump(include={"category", "urgency", "description"}) == {
        "category": "damaged_item",
        "urgency": "high",
        "description": SPANISH_DESCRIPTION,  # the customer's words, not translated
    }


async def test_each_turn_records_its_language():
    record = await make_runner().run(ScriptedChannel(SPANISH))

    customer = [t.language for t in record.turns if t.role is Speaker.CUSTOMER]
    agent = [t.language for t in record.turns if t.role is Speaker.AGENT]
    assert customer == [None, "es", None, None, None]  # only clear turns are called
    assert agent == ["en", "en", "es", "es", "es", "es"]  # the language each reply was written in


async def test_a_portuguese_conversation_is_confirmed_with_isso_mesmo_and_closed_in_portuguese():
    record = await make_runner().run(ScriptedChannel(PORTUGUESE))

    assert record.language == "pt"
    assert record.status == "complete"
    lines = agent_lines(record)
    assert lines[-2].startswith("Vou ler o seu ticket.")
    assert "um item danificado, com urgência crítica" in lines[-2]
    assert lines[-1].startswith("Obrigado, seu ticket foi enviado.")


async def test_a_short_answer_does_not_switch_the_language_back():
    record = await make_runner().run(ScriptedChannel([*SPANISH[:2], "ok"]))

    assert record.language == "es"
    assert agent_lines(record)[-1].startswith("De acuerdo, lo dejamos aquí.")  # end of input


async def test_voice_follows_the_recognised_language_and_the_channel_is_told_it():
    heard = SttInfo(confidence=0.9, language="pt", audio_ms=1500)
    channel = ScriptedChannel(
        [Utterance(text="o pedido NG-123456", stt=heard)], kind=ChannelKind.VOICE
    )

    record = await make_runner().run(channel)

    assert record.language == "pt"
    assert record.turns[1].language == "pt"  # the evidence for the switch: Whisper's language
    assert channel.languages[0] == "en"  # the greeting
    assert channel.languages[-1] == "pt"  # the closing line on end of input


async def test_a_step_wise_conversation_replies_in_the_customer_language():
    runner = make_runner()
    step = await runner.start(ChannelKind.TEXT)

    for said in SPANISH:
        step = await runner.step(step.snapshot, said)

    assert step.snapshot.record.language == "es"
    assert step.replies[-1].startswith("Gracias, su ticket está enviado.")


async def test_the_saved_elsewhere_note_is_in_the_customer_language():
    broken = InMemoryConversationRepository(fail_with=StorageError("read-only file system"))
    channel = ScriptedChannel(SPANISH[:2])

    await make_runner(broken, fallback=InMemoryConversationRepository()).run(channel)

    assert channel.sent[-1].startswith("Nota: no pude guardar nuestra conversación")
