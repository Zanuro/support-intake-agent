"""ChatModel port (what the agent needs from an LLM) and its adapters."""

from intake_agent.llm.fake import FakeChatModel
from intake_agent.llm.port import (
    BadModelResponseError,
    ChatMessage,
    ChatModel,
    ChatModelError,
    ChatModelErrorKind,
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    ModelNotFoundError,
    ModelResponse,
    Role,
    StructuredChatModel,
    ToolCall,
    ToolSpec,
)

__all__ = [
    "BadModelResponseError",
    "ChatMessage",
    "ChatModel",
    "ChatModelError",
    "ChatModelErrorKind",
    "ChatModelTimeoutError",
    "ChatModelUnavailableError",
    "FakeChatModel",
    "ModelNotFoundError",
    "ModelResponse",
    "Role",
    "StructuredChatModel",
    "ToolCall",
    "ToolSpec",
]
