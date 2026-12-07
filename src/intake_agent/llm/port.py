"""ChatModel port: one chat completion with tool definitions. No vendor imports."""

from collections.abc import Callable, Sequence
from enum import StrEnum
from typing import Protocol, runtime_checkable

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


class Fallback(BaseModel):
    """A model later in a fallback chain answered (TASK-022): which one, and why the ones before
    it didn't (e.g. "groq:qwen/qwen3.8-27b rate limited: daily cap")."""

    model_config = ConfigDict(frozen=True)

    model_id: str
    reason: str

    @property
    def note(self) -> str:
        """How the record says it: "answered by <model> (<reason>)"."""
        return f"answered by {self.model_id} ({self.reason})"


class ModelResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str = ""
    tool_calls: list[ToolCall] = []
    fallback: Fallback | None = None  # set only when a fallback model gave this answer


class ChatModel(Protocol):
    @property
    def model_id(self) -> str:
        """Model identifier recorded in the conversation metadata."""
        ...

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse: ...


@runtime_checkable
class StreamingChatModel(Protocol):
    async def complete_stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        preview: Callable[[str], None],
    ) -> ModelResponse: ...


class StructuredChatModel(Protocol):
    """A chat completion whose answer is constrained to a JSON schema (e.g. the summary)."""

    @property
    def model_id(self) -> str: ...

    async def complete_json(
        self, messages: Sequence[ChatMessage], schema: dict[str, JsonValue]
    ) -> ModelResponse:
        """The model's raw answer as `text`: JSON text meant to match `schema` (untrusted,
        unvalidated); `fallback` says when a fallback model gave it."""
        ...


class ChatModelErrorKind(StrEnum):
    """How a model call failed; stored as the `kind` of an `errors[]` entry (stage `llm`)."""

    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    MODEL_NOT_FOUND = "model_not_found"
    BAD_RESPONSE = "bad_response"
    RATE_LIMITED = "rate_limited"  # a hosted endpoint's request/token quota (HTTP 429)
    AUTH_FAILED = "auth_failed"  # a hosted endpoint rejected the API key (HTTP 401/403)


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


class RateLimitedError(ChatModelError):
    """A hosted endpoint refused the call for now (quota per minute/day); `retry_after_s` is the
    wait it asked for, when it said."""

    kind = ChatModelErrorKind.RATE_LIMITED

    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class ChatModelAuthError(ChatModelError):
    """A hosted endpoint rejected the API key. The message names the setting, never the key."""

    kind = ChatModelErrorKind.AUTH_FAILED
