"""Fake ChatModel: deterministic stand-in for tests and offline runs (no model runtime).

With a script it returns the scripted responses in order. Without one (or once the script is used
up) it plays a simple intake assistant that asks for one field at a time: it proposes the
customer's whole message as the field it last asked for via `update_ticket`, then phrases its reply
from the tool result (re-ask with the hint, or ask for the next missing field), so `make chat`
works offline. A scripted `update_ticket` call can carry several fields at once.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ValidationError

from intake_agent.llm.port import (
    ChatMessage,
    ChatModelError,
    ModelResponse,
    Role,
    ToolCall,
    ToolSpec,
)

UPDATE_TICKET_TOOL = "update_ticket"
FIRST_FIELD = "order_number"
# How this Fake asks for each field (a real model phrases its own questions from the prompt).
QUESTIONS = {
    "order_number": "What's your order number? It looks like NG-123456.",
    "description": "What went wrong with your order?",
    "category": "What kind of problem is it: shipping delay, damaged item, wrong item, "
    "return or refund, billing, account, or other?",
    "urgency": "How urgent is it: low, medium, high or critical?",
}
DONE = "Thanks, I have everything I need."


class _Rejection(BaseModel):
    field: str
    value: str
    hint: str


class _ToolResult(BaseModel):
    """The parts of an `update_ticket` result this Fake reads to phrase its reply."""

    accepted: dict[str, str] = {}
    rejected: list[_Rejection] = []
    missing: list[str] = []
    error: str | None = None


class FakeChatModel:
    """Returns scripted responses in order (a scripted `ChatModelError` is raised instead) and
    records every request it receives."""

    model_id = "fake-scripted"

    def __init__(self, script: Sequence[ModelResponse | ChatModelError] = ()) -> None:
        self._script = list(script)
        self._asking = FIRST_FIELD
        self.requests: list[list[ChatMessage]] = []

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        self.requests.append(list(messages))
        if self._script:
            scripted = self._script.pop(0)
            if isinstance(scripted, ChatModelError):
                raise scripted
            return scripted
        return self._default_response(messages[-1])

    def _default_response(self, last: ChatMessage) -> ModelResponse:
        if last.role is Role.USER:
            call = ToolCall(name=UPDATE_TICKET_TOOL, arguments={self._asking: last.content})
            return ModelResponse(tool_calls=[call])
        if last.role is Role.TOOL:
            return ModelResponse(text=self._reply_to(last.content))
        return ModelResponse(text=_question(self._asking))

    def _reply_to(self, tool_content: str) -> str:
        try:
            result = _ToolResult.model_validate_json(tool_content)
        except ValidationError:
            result = _ToolResult(error="unreadable tool result")
        if result.error is not None:
            return f"Sorry, I couldn't process that. {_question(self._asking)}"
        if result.rejected:
            rejection = result.rejected[0]
            self._asking = rejection.field
            return f"Sorry, {rejection.value} doesn't work. {rejection.hint}"
        if not result.missing:
            return DONE
        self._asking = result.missing[0]
        return f"Thanks, noted. {_question(self._asking)}"


def _question(field: str) -> str:
    return QUESTIONS.get(field, f"Could you tell me your {field.replace('_', ' ')}?")
