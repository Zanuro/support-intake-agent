"""Per-call LLM timings for the latency suite come from a wrapper around the ChatModel port."""

from intake_agent.evals.timing import TimedChatModel
from intake_agent.llm import FakeChatModel, ModelResponse


async def test_each_model_call_is_timed_and_its_answer_passed_on_unchanged():
    ticks = iter([1.0, 1.25, 2.0, 2.5])
    timed = TimedChatModel(
        FakeChatModel([ModelResponse(text="a"), ModelResponse(text="b")]), timer=lambda: next(ticks)
    )

    first = await timed.complete([], [])
    second = await timed.complete([], [])

    assert (first.text, second.text) == ("a", "b")
    assert timed.calls_ms == [250.0, 500.0]
    assert timed.model_id == "fake-scripted"
