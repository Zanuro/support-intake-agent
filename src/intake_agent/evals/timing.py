"""Timing wrapper around the ChatModel port (the latency suite's per-call LLM timings)."""

import time
from collections.abc import Callable, Sequence

from intake_agent.llm import ChatMessage, ChatModel, ModelResponse, ToolSpec


class TimedChatModel:
    """A ChatModel that passes every call on and records how long it took (failed calls too)."""

    def __init__(self, model: ChatModel, timer: Callable[[], float] = time.perf_counter) -> None:
        self._model = model
        self._timer = timer
        self.calls_ms: list[float] = []

    @property
    def model_id(self) -> str:
        return self._model.model_id

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        started = self._timer()
        try:
            return await self._model.complete(messages, tools)
        finally:
            self.calls_ms.append((self._timer() - started) * 1000)
