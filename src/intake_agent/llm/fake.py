"""Fake ChatModel: deterministic stand-in for tests and offline runs (no model runtime).

With a script it returns the scripted responses in order. Without one (or once the script is used
up) it plays a simple intake assistant: it proposes the customer's message as the order number via
`update_ticket`, then phrases its reply from the tool result, so `make chat` works offline.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ValidationError

from intake_agent.llm.port import ChatMessage, ModelResponse, Role, ToolCall, ToolSpec

UPDATE_TICKET_TOOL = "update_ticket"


class _Rejection(BaseModel):
    value: str
    hint: str


class _ToolResult(BaseModel):
    """The parts of an `update_ticket` result this Fake reads to phrase its reply."""

    accepted: dict[str, str] = {}
    rejected: list[_Rejection] = []
    error: str | None = None


class FakeChatModel:
    """Returns scripted responses in order and records every request it receives."""

    model_id = "fake-scripted"

    def __init__(self, script: Sequence[ModelResponse] = ()) -> None:
        self._script = list(script)
        self.requests: list[list[ChatMessage]] = []

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        self.requests.append(list(messages))
        if self._script:
            return self._script.pop(0)
        return _default_response(messages[-1])


def _default_response(last: ChatMessage) -> ModelResponse:
    if last.role is Role.USER:
        call = ToolCall(name=UPDATE_TICKET_TOOL, arguments={"order_number": last.content})
        return ModelResponse(tool_calls=[call])
    if last.role is Role.TOOL:
        return ModelResponse(text=_reply_to(last.content))
    return ModelResponse(text="Could you tell me your order number?")


def _reply_to(tool_content: str) -> str:
    try:
        result = _ToolResult.model_validate_json(tool_content)
    except ValidationError:
        result = _ToolResult(error="unreadable tool result")
    if result.error is not None:
        return "Sorry, I couldn't process that. Could you repeat your order number?"
    if result.rejected:
        rejection = result.rejected[0]
        return f"Sorry, {rejection.value} isn't a valid order number. {rejection.hint}"
    if "order_number" in result.accepted:
        return f"Thanks, I've noted order {result.accepted['order_number']}."
    return "Could you tell me your order number?"
