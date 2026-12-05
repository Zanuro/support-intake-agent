"""ChatModel port: one chat completion with tool definitions. No vendor imports."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, JsonValue


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ToolCall(BaseModel):
    """A tool call as the model produced it. Untrusted: names and arguments are validated later."""

    model_config = ConfigDict(frozen=True)

    name: str
    arguments: dict[str, JsonValue]


class ChatMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = []
    tool_name: str | None = None


class ToolSpec(BaseModel):
    """A tool the model may call; `parameters` is a JSON schema."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    parameters: dict[str, JsonValue]


class ModelResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str = ""
    tool_calls: list[ToolCall] = []


class ChatModel(Protocol):
    @property
    def model_id(self) -> str:
        """Model identifier recorded in the conversation metadata."""
        ...

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse: ...
