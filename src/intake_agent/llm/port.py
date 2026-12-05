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
    """A tool call as the model produced it. Untrusted: names and arguments are validated later.

    `parse_error` is set when the model tried to call a tool but its call couldn't be read (e.g.
    broken JSON); the agent then returns a tool error instead of running it.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    arguments: dict[str, JsonValue]
    parse_error: str | None = None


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


class StructuredChatModel(Protocol):
    """A chat completion whose answer is constrained to a JSON schema (e.g. the summary)."""

    @property
    def model_id(self) -> str: ...

    async def complete_json(
        self, messages: Sequence[ChatMessage], schema: dict[str, JsonValue]
    ) -> str:
        """The model's raw answer: JSON text meant to match `schema` (untrusted, unvalidated)."""
        ...


class ChatModelErrorKind(StrEnum):
    """How a model call failed; stored as the `kind` of an `errors[]` entry (stage `llm`)."""

    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    MODEL_NOT_FOUND = "model_not_found"
    BAD_RESPONSE = "bad_response"


class ChatModelError(Exception):
    """A model call failed. Adapters translate vendor exceptions into a subclass of this."""

    kind: ChatModelErrorKind


class ChatModelUnavailableError(ChatModelError):
    """The model runtime can't be reached (not running, connection dropped)."""

    kind = ChatModelErrorKind.UNAVAILABLE


class ChatModelTimeoutError(ChatModelError):
    """The model didn't answer within the request timeout."""

    kind = ChatModelErrorKind.TIMEOUT


class ModelNotFoundError(ChatModelError):
    """The runtime is up but the configured model isn't available (e.g. not pulled)."""

    kind = ChatModelErrorKind.MODEL_NOT_FOUND


class BadModelResponseError(ChatModelError):
    """The runtime answered, but with something unusable (server error, unreadable body)."""

    kind = ChatModelErrorKind.BAD_RESPONSE
