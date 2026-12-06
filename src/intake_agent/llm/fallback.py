"""FallbackChatModel (TASK-022): the ChatModel ports over an ordered chain of models.

The hosted demo's models each have their own free-tier quota. A call goes to the first model not
known to be over its daily cap; a rate-limited call (HTTP 429) moves to the next model at once.
"""

import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Protocol

from pydantic import JsonValue

from intake_agent.clock import Clock
from intake_agent.llm.port import (
    ChatMessage,
    ChatModel,
    Fallback,
    ModelResponse,
    RateLimitedError,
    StructuredChatModel,
    ToolSpec,
)

# A daily cap with no Retry-After is skipped this long, then tried again.
DEFAULT_CAP_COOLDOWN = timedelta(minutes=10)
# A per-minute limit asks for seconds; a wait longer than this can only be a daily quota.
MAX_PER_MINUTE_WAIT_S = 60.0
# How the server names a daily quota (Groq: "tokens per day (TPD)", "requests per day (RPD)").
_DAILY_QUOTA = re.compile(r"\bper day\b|\b[TR]PD\b", re.IGNORECASE)


class ChainModel(ChatModel, StructuredChatModel, Protocol):
    """A model in the chain answers both kinds of call (turns and the summary)."""


def is_daily_cap(error: RateLimitedError) -> bool:
    """A 429 for a quota per day (named in the message, or a wait no per-minute limit asks for),
    as opposed to one per minute that clears in seconds."""
    long_wait = error.retry_after_s is not None and error.retry_after_s > MAX_PER_MINUTE_WAIT_S
    return long_wait or _DAILY_QUOTA.search(str(error)) is not None


class DailyCaps:
    """Which models have used up their daily quota, and until when. One per process (the web
    demo's requests share it), so a capped model is skipped by every later call, not re-asked."""

    def __init__(self, clock: Clock, cooldown: timedelta = DEFAULT_CAP_COOLDOWN) -> None:
        self._clock = clock
        self._cooldown = cooldown
        self._until: dict[str, datetime] = {}

    def now(self) -> datetime:
        return self._clock.now()

    def capped_until(self, model_id: str) -> datetime | None:
        """When the model's cap ends; None when it isn't (or no longer) capped."""
        until = self._until.get(model_id)
        if until is None or until <= self._clock.now():
            return None
        return until

    def mark(self, model_id: str, retry_after_s: float | None) -> None:
        """The model hit its daily cap: skip it for its Retry-After (or the default cooldown)."""
        wait = self._cooldown if retry_after_s is None else timedelta(seconds=retry_after_s)
        self._until[model_id] = self._clock.now() + wait


class FallbackChatModel:
    def __init__(self, models: Sequence[ChainModel], caps: DailyCaps) -> None:
        if not models:
            raise ValueError("a fallback chain needs at least one model")
        self._models = list(models)
        self._caps = caps

    @property
    def model_id(self) -> str:
        return self._models[0].model_id

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        return await self._first_answer(lambda model: model.complete(messages, tools))

    async def complete_json(
        self, messages: Sequence[ChatMessage], schema: dict[str, JsonValue]
    ) -> ModelResponse:
        return await self._first_answer(lambda model: model.complete_json(messages, schema))

    async def _first_answer(
        self, call: Callable[[ChainModel], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        """The answer of the first model that isn't rate limited; a fallback answer says so."""
        skipped: list[str] = []
        cap_ends: list[datetime] = []
        limited: RateLimitedError | None = None
        for model in self._models:
            until = self._caps.capped_until(model.model_id)
            if until is not None:
                skipped.append(f"{model.model_id} skipped: daily cap until {_clock_time(until)}")
                cap_ends.append(until)
                continue
            try:
                response = await call(model)
            except RateLimitedError as exc:
                limited = exc
                if is_daily_cap(exc):
                    self._caps.mark(model.model_id, exc.retry_after_s)
                    skipped.append(f"{model.model_id} rate limited: daily cap")
                else:
                    skipped.append(f"{model.model_id} rate limited: per minute")
                continue
            if not skipped:
                return response
            fallback = Fallback(model_id=model.model_id, reason="; ".join(skipped))
            return response.model_copy(update={"fallback": fallback})
        if limited is not None:
            raise limited
        # Every model is known to be over its daily cap: no call is made; the wait is until the
        # first cap ends (longer than the agent's retry bound, so it apologises at once).
        wait = (min(cap_ends) - self._caps.now()).total_seconds()
        raise RateLimitedError("every model is over its quota (" + "; ".join(skipped) + ")", wait)


def _clock_time(moment: datetime) -> str:
    return moment.strftime("%H:%M:%S %Z")
