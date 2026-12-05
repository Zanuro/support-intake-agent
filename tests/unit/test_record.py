from datetime import UTC, datetime, timedelta

from intake_agent.agent import IntakeAgent
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

START = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)


async def run_conversation(utterances):
    repository = InMemoryConversationRepository()
    runner = SessionRunner(
        agent=IntakeAgent(FakeChatModel(), max_llm_calls=3),
        repository=repository,
        clock=FakeClock(START, tick=SECOND),
        ids=SequentialIds(prefix="conv"),
    )
    record = await runner.run(ScriptedChannel(utterances))
    return repository.get(record.conversation_id)


async def test_record_ids_and_timestamps_come_from_the_injected_clock_and_id_generator():
    stored = await run_conversation(["NG-123456"])

    assert stored.schema_version == "1"
    assert stored.conversation_id == "conv-1"
    assert stored.ticket is not None
    assert stored.ticket.ticket_id == "conv-2"
    assert stored.started_at == START
    assert [turn.at for turn in stored.turns] == [START + n * SECOND for n in range(1, 5)]
    assert stored.ended_at is not None and stored.ended_at > stored.turns[-1].at
    assert stored.metadata.prompt_version == "intake-v1"
    assert stored.metadata.models == {"chat": "fake-scripted"}
    assert stored.metadata.caps == {"max_llm_calls_per_turn": 3}


async def test_same_conversation_produces_byte_identical_records():
    first = await run_conversation(["NG-12", "NG-123456"])
    second = await run_conversation(["NG-12", "NG-123456"])

    assert first.model_dump_json() == second.model_dump_json()


async def test_agent_replies_record_their_latency_from_the_customer_turn():
    stored = await run_conversation(["NG-123456"])

    # greeting, customer, reply (one clock tick after the customer turn), closing
    assert [turn.latency_ms for turn in stored.turns] == [None, None, 1000, None]
