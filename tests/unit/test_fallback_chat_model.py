"""FallbackChatModel (TASK-022): an ordered chain of models; a rate-limited call moves to the next
model at once, a daily cap is remembered until its Retry-After. Scripted Fakes, a manual clock."""

from datetime import UTC, datetime, timedelta

import pytest

from intake_agent.llm import (
    BadModelResponseError,
    ChatMessage,
    ChatModelAuthError,
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    FakeChatModel,
    Fallback,
    ModelNotFoundError,
    ModelResponse,
    RateLimitedError,
    Role,
)
from intake_agent.llm.fallback import (
    DEFAULT_CAP_COOLDOWN,
    DailyCaps,
    FallbackChatModel,
    is_daily_cap,
)

START = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
USER_HI = [ChatMessage(role=Role.USER, content="hi")]


class ManualClock:
    """Stands still until the test moves it."""

    def __init__(self, now: datetime = START) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, by: timedelta) -> None:
        self._now += by


class NamedFake(FakeChatModel):
    """A scripted Fake with its own model id (the chain names the model that answered)."""

    def __init__(self, model_id: str, script=(), summaries=()) -> None:
        super().__init__(script, summaries)
        self.model_id = model_id


def chain(*models: FakeChatModel, clock: ManualClock | None = None) -> FallbackChatModel:
    return FallbackChatModel(models, DailyCaps(clock if clock is not None else ManualClock()))


async def test_the_first_model_answers_when_it_can_and_the_next_is_never_called():
    primary = NamedFake("groq:primary", [ModelResponse(text="Hello!")])
    backup = NamedFake("groq:backup", [ModelResponse(text="unused")])

    response = await chain(primary, backup).complete(USER_HI, [])

    assert response == ModelResponse(text="Hello!")  # no fallback note
    assert len(primary.requests) == 1 and backup.requests == []


PER_MINUTE = (
    "https://api.groq.com/openai/v1 is rate limiting us (HTTP 429: Rate limit reached for model "
    "`qwen/qwen3.8-27b` in organization `org_***` service tier `on_demand` on tokens per minute "
    "(TPM): Limit 8000, Used 7200, Requested 1700. Please try again in 6.9s.)"
)
DAILY_CAP = (
    "https://api.groq.com/openai/v1 is rate limiting us (HTTP 429: Rate limit reached for model "
    "`qwen/qwen3.8-27b` in organization `org_***` service tier `on_demand` on tokens per day "
    "(TPD): Limit 200000, Used 199886, Requested 1748. Please try again in 11m30.3s.)"
)


async def test_a_rate_limited_primary_hands_the_call_to_the_next_model_which_is_named():
    primary = NamedFake("groq:primary", [RateLimitedError(PER_MINUTE, retry_after_s=7)])
    backup = NamedFake("groq:backup", [ModelResponse(text="Hello from the backup!")])

    response = await chain(primary, backup).complete(USER_HI, [])

    assert response.text == "Hello from the backup!"
    assert response.fallback == Fallback(
        model_id="groq:backup", reason="groq:primary rate limited: per minute"
    )
    assert response.fallback.note == (
        "answered by groq:backup (groq:primary rate limited: per minute)"
    )
    assert backup.requests == primary.requests  # the same conversation, sent on at once


async def test_a_daily_cap_is_remembered_so_later_calls_skip_that_model_until_its_retry_after():
    clock = ManualClock()
    primary = NamedFake(
        "groq:primary",
        [RateLimitedError(DAILY_CAP, retry_after_s=690), ModelResponse(text="primary again")],
    )
    backup = NamedFake("groq:backup", [ModelResponse(text="one"), ModelResponse(text="two")])
    model = chain(primary, backup, clock=clock)

    first = await model.complete(USER_HI, [])
    clock.advance(timedelta(minutes=5))
    second = await model.complete(USER_HI, [])
    clock.advance(timedelta(minutes=7))  # 12 min after the cap: its 690 s are over
    third = await model.complete(USER_HI, [])

    assert first.fallback is not None
    assert first.fallback.reason == "groq:primary rate limited: daily cap"
    assert len(primary.requests) == 2  # skipped on the second call, tried again on the third
    assert second.text == "two" and second.fallback is not None
    assert second.fallback.reason == "groq:primary skipped: daily cap until 12:11:30 UTC"
    assert third == ModelResponse(text="primary again")


async def test_a_per_minute_limit_is_not_remembered():
    primary = NamedFake(
        "groq:primary",
        [RateLimitedError(PER_MINUTE, retry_after_s=7), ModelResponse(text="primary again")],
    )
    backup = NamedFake("groq:backup", [ModelResponse(text="backup")])
    model = chain(primary, backup)

    await model.complete(USER_HI, [])
    response = await model.complete(USER_HI, [])

    assert response == ModelResponse(text="primary again")


@pytest.mark.parametrize(
    ("message", "retry_after_s", "daily"),
    [
        (DAILY_CAP, 690, True),
        ("HTTP 429: ... on requests per day (RPD): Limit 1000, Used 1000", None, True),
        ("HTTP 429: too many requests", 300, True),  # no per-minute limit asks for 5 minutes
        (PER_MINUTE, 7, False),
        ("HTTP 429: too many requests", 60, False),
        ("HTTP 429: too many requests", None, False),
    ],
)
def test_a_daily_cap_is_told_apart_from_a_per_minute_limit(message, retry_after_s, daily):
    assert is_daily_cap(RateLimitedError(message, retry_after_s=retry_after_s)) is daily


async def test_a_daily_cap_without_retry_after_is_skipped_for_the_default_cooldown():
    clock = ManualClock()
    primary = NamedFake("groq:primary", [RateLimitedError(DAILY_CAP), ModelResponse(text="back")])
    backup = NamedFake("groq:backup", [ModelResponse(text="one"), ModelResponse(text="two")])
    model = chain(primary, backup, clock=clock)

    await model.complete(USER_HI, [])
    clock.advance(DEFAULT_CAP_COOLDOWN - timedelta(seconds=1))
    still_skipped = await model.complete(USER_HI, [])
    clock.advance(timedelta(seconds=1))
    tried_again = await model.complete(USER_HI, [])

    assert still_skipped.text == "two"
    assert tried_again == ModelResponse(text="back")


@pytest.mark.parametrize(
    "error",
    [
        ChatModelTimeoutError("no answer in time"),
        ChatModelUnavailableError("not reachable"),
        ChatModelAuthError("rejected the API key"),
        BadModelResponseError("unreadable answer"),
        ModelNotFoundError("no such model"),
    ],
)
async def test_other_errors_are_raised_as_before_not_failed_over(error):
    primary = NamedFake("groq:primary", [error])
    backup = NamedFake("groq:backup", [ModelResponse(text="unused")])

    with pytest.raises(type(error)):
        await chain(primary, backup).complete(USER_HI, [])

    assert backup.requests == []  # the agent's own retry / apology handles it


async def test_a_non_429_error_of_the_fallback_model_is_raised_too():
    primary = NamedFake("groq:primary", [RateLimitedError(PER_MINUTE, retry_after_s=7)])
    backup = NamedFake("groq:backup", [ChatModelTimeoutError("no answer in time")])

    with pytest.raises(ChatModelTimeoutError):
        await chain(primary, backup).complete(USER_HI, [])


async def test_every_model_rate_limited_raises_the_last_rate_limit():
    last = RateLimitedError(PER_MINUTE, retry_after_s=4)
    primary = NamedFake("groq:primary", [RateLimitedError(DAILY_CAP, retry_after_s=690)])
    backup = NamedFake("groq:backup", [last])

    with pytest.raises(RateLimitedError) as raised:
        await chain(primary, backup).complete(USER_HI, [])

    assert raised.value is last  # its Retry-After decides the agent's one retry


async def test_every_model_capped_raises_a_rate_limit_without_calling_any():
    clock = ManualClock()
    primary = NamedFake("groq:primary", [RateLimitedError(DAILY_CAP, retry_after_s=600)])
    backup = NamedFake("groq:backup", [RateLimitedError(DAILY_CAP, retry_after_s=900)])
    model = chain(primary, backup, clock=clock)
    with pytest.raises(RateLimitedError):
        await model.complete(USER_HI, [])
    clock.advance(timedelta(minutes=1))

    with pytest.raises(RateLimitedError) as raised:
        await model.complete(USER_HI, [])

    assert (len(primary.requests), len(backup.requests)) == (1, 1)  # no call the second time
    assert raised.value.retry_after_s == 540  # until the first cap ends
    assert "daily cap" in str(raised.value)


async def test_the_summary_call_follows_the_same_chain_and_says_which_model_answered():
    primary = NamedFake("groq:primary", summaries=[RateLimitedError(DAILY_CAP, retry_after_s=690)])
    backup = NamedFake("groq:backup", summaries=['{"summary": "from the backup"}'])
    model = chain(primary, backup)

    answer = await model.complete_json(USER_HI, {"type": "object"})
    again = await model.complete_json(USER_HI, {"type": "object"})  # the cap is remembered

    assert answer.text == '{"summary": "from the backup"}'
    assert answer.fallback == Fallback(
        model_id="groq:backup", reason="groq:primary rate limited: daily cap"
    )
    assert again.fallback is not None and len(primary.json_requests) == 1


def test_a_chain_needs_at_least_one_model():
    with pytest.raises(ValueError, match="at least one model"):
        FallbackChatModel([], DailyCaps(ManualClock()))
