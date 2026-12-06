import json
from datetime import UTC, datetime, timedelta

from intake_agent.agent import PROMPT_VERSION, IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.channels import ScriptedChannel
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel
from intake_agent.session import SessionRunner
from intake_agent.storage import InMemoryConversationRepository

START = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)
FULL_TICKET = ["NG-123456", "The tent pole snapped on first use", "broken", "asap", "yes"]
SUMMARY = json.dumps(
    {
        "summary": "Tent pole snapped on first use; ticket TKT-1 submitted.",
        "key_points": ["Order number: NG-123456"],
        "customer_goal": "Get the tent pole replaced.",
        "next_action": "Follow up on ticket TKT-1.",
    }
)


async def run_conversation(utterances):
    repository = InMemoryConversationRepository()
    runner = SessionRunner(
        agent=IntakeAgent(FakeChatModel(), max_llm_calls=3),
        repository=repository,
        clock=FakeClock(START, tick=SECOND),
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[SUMMARY]), timeout_s=5),
    )
    record = await runner.run(ScriptedChannel(utterances))
    return repository.get(record.conversation_id)


async def test_record_ids_and_timestamps_come_from_the_injected_clock_and_id_generator():
    stored = await run_conversation(FULL_TICKET)

    assert stored.schema_version == "1"
    assert stored.conversation_id == "conv-1"
    assert stored.ticket is not None
    assert stored.ticket.ticket_id == "TKT-1"
    assert stored.started_at == START
    assert [turn.at for turn in stored.turns] == [START + n * SECOND for n in range(1, 12)]
    assert stored.ended_at is not None and stored.ended_at > stored.turns[-1].at
    assert stored.metadata.prompt_version == PROMPT_VERSION
    assert stored.metadata.models == {"chat": "fake-scripted", "summary": "fake-scripted"}
    assert stored.metadata.caps == {
        "max_llm_calls_per_turn": 3,
        "max_reasks_per_field": 3,
        "max_customer_turns": 20,
        "max_call_cap_turns": 2,
        "max_model_failures": 3,
    }


async def test_same_conversation_produces_byte_identical_records():
    first = await run_conversation(["NG-12", *FULL_TICKET])
    second = await run_conversation(["NG-12", *FULL_TICKET])

    assert first.model_dump_json() == second.model_dump_json()


async def test_agent_replies_record_their_latency_from_the_customer_turn():
    stored = await run_conversation(FULL_TICKET)

    # greeting, 5 x (customer, reply a tick later): 4 answers (the last read back), yes + closing
    assert [turn.latency_ms for turn in stored.turns] == [None, *[None, 1000] * 5]


class SlowToSpeakChannel(ScriptedChannel):
    """Each reply takes the speaker 5 clock ticks to play (like a voice reply being heard)."""

    def __init__(self, utterances, clock):
        super().__init__(utterances)
        self._clock = clock

    async def send(self, text, language=None):
        await super().send(text)
        for _ in range(5):
            self._clock.now()


async def test_reply_latency_is_the_time_to_answer_not_the_time_spent_speaking_it():
    clock = FakeClock(START, tick=SECOND)
    repository = InMemoryConversationRepository()
    runner = SessionRunner(
        agent=IntakeAgent(FakeChatModel(), max_llm_calls=3),
        repository=repository,
        clock=clock,
        ids=SequentialIds(prefix="conv"),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(summaries=[SUMMARY]), timeout_s=5),
    )

    record = await runner.run(SlowToSpeakChannel(FULL_TICKET, clock))

    latencies = [t.latency_ms for t in repository.get(record.conversation_id).turns]
    assert latencies == [None, *[None, 1000] * 5]
