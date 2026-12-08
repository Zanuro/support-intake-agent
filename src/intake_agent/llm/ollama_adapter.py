"""Ollama ChatModel adapter (ADR-B): native tool calling and JSON-schema structured output
(the summary) against a local Ollama server.

Maps port messages and tools to Ollama's chat request and the reply back to a `ModelResponse`.
Thinking is switched off: conversation turns are latency-bound.
"""

import json
import re
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager

import httpx
from ollama import AsyncClient, Message, ResponseError, Tool
from pydantic import JsonValue, TypeAdapter, ValidationError

from intake_agent.llm.port import (
    BadModelResponseError,
    ChatMessage,
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    ModelNotFoundError,
    ModelResponse,
    Role,
    ToolCall,
    ToolSpec,
)

_ARGUMENTS = TypeAdapter(dict[str, JsonValue])
HTTP_NOT_FOUND = 404
TOOL_CALL_TAG = "<tool_call>"  # how Qwen-style templates mark a tool call in the raw output
_TOOL_NAME = re.compile(r'"name"\s*:\s*"([^"]*)"')
MAX_RAW_CALL_CHARS = 300


class OllamaChatModel:
    def __init__(
        self,
        client: AsyncClient,
        model: str,
        keep_alive: str | None = None,
        num_ctx: int | None = None,
    ) -> None:
        self._client = client
        self._model = model
        self._keep_alive = keep_alive
        # The same context size on every call: a different one makes Ollama reload the model.
        self._options = {"num_ctx": num_ctx} if num_ctx else None

    @property
    def model_id(self) -> str:
        return self._model

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        request_messages = to_ollama_messages(messages)
        request_tools = [to_ollama_tool(tool) for tool in tools]
        with self._translated_errors():
            response = await self._client.chat(
                self._model,
                request_messages,
                tools=request_tools,
                think=False,
                keep_alive=self._keep_alive,
                options=self._options,
            )
        return to_model_response(response.message)

    async def complete_stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        preview: Callable[[str], None],
    ) -> ModelResponse:
        """Send cumulative prose for speculative synthesis; dispatch tools only after done."""
        text = ""
        calls: list[Message.ToolCall] = []
        finished = False
        with self._translated_errors():
            chunks = await self._client.chat(
                self._model,
                to_ollama_messages(messages),
                tools=[to_ollama_tool(t) for t in tools],
                stream=True,
                think=False,
                keep_alive=self._keep_alive,
                options=self._options,
            )
            async for chunk in chunks:
                calls.extend(chunk.message.tool_calls or [])
                if chunk.message.content:
                    text += chunk.message.content
                    if not calls:
                        preview(text)
                finished = bool(chunk.done)
        if not finished:
            raise BadModelResponseError("Ollama closed the stream before the final message.")
        return to_model_response(Message(role="assistant", content=text, tool_calls=calls))

    async def complete_json(
        self, messages: Sequence[ChatMessage], schema: dict[str, JsonValue]
    ) -> ModelResponse:
        """Ollama's structured output: `format` constrains decoding to the JSON schema."""
        with self._translated_errors():
            response = await self._client.chat(
                self._model,
                to_ollama_messages(messages),
                format=schema,
                think=False,
                keep_alive=self._keep_alive,
                options=self._options,
            )
        return ModelResponse(text=response.message.content or "")

    async def check_ready(self) -> None:
        """Startup check: Ollama answers and the configured model is pulled."""
        with self._translated_errors():
            listing = await self._client.list()
        if _with_tag(self._model) not in {model.model for model in listing.models}:
            raise self._not_found()

    @contextmanager
    def _translated_errors(self) -> Generator[None]:
        """Vendor exceptions → the port's `ChatModelError` subclasses."""
        try:
            yield
        except httpx.TimeoutException as exc:
            raise ChatModelTimeoutError(
                f"no answer from Ollama in time ({type(exc).__name__})"
            ) from exc
        except (ConnectionError, httpx.TransportError) as exc:  # ConnectError → ConnectionError
            raise ChatModelUnavailableError(
                f"Ollama is not reachable ({exc}). Start it with: ollama serve"
            ) from exc
        except ResponseError as exc:
            if exc.status_code == HTTP_NOT_FOUND:
                raise self._not_found() from exc
            raise BadModelResponseError(f"Ollama answered with an error: {exc}") from exc
        except (json.JSONDecodeError, ValidationError) as exc:
            raise BadModelResponseError(f"unreadable answer from Ollama: {exc}") from exc

    def _not_found(self) -> ModelNotFoundError:
        return ModelNotFoundError(
            f"Model {self._model} is not available in Ollama. "
            f"Pull it with: ollama pull {self._model}"
        )


def _with_tag(model: str) -> str:
    """Ollama lists an untagged model as `<name>:latest`."""
    return model if ":" in model else f"{model}:latest"


def to_ollama_messages(messages: Sequence[ChatMessage]) -> list[Message]:
    """Port messages → Ollama messages.

    Only a leading system message keeps the system role: Ollama's chat templates hoist every system
    message into the first system block, which would move a per-turn note (the state brief) to the
    front of the prompt and change the prefix Ollama reuses from its KV cache on every turn.
    """
    return [
        _to_ollama_message(message, keep_system=index == 0)
        for index, message in enumerate(messages)
    ]


def _to_ollama_message(message: ChatMessage, keep_system: bool) -> Message:
    role = Role.USER if message.role is Role.SYSTEM and not keep_system else message.role
    calls = [
        Message.ToolCall(function=Message.ToolCall.Function(name=c.name, arguments=c.arguments))
        for c in message.tool_calls
    ]
    return Message(
        role=role.value,
        content=message.content,
        tool_calls=calls or None,
        tool_name=message.tool_name,
    )


def to_ollama_tool(tool: ToolSpec) -> Tool:
    return Tool.model_validate({"type": "function", "function": tool.model_dump()})


def to_model_response(message: Message) -> ModelResponse:
    """Ollama's reply message → port response."""
    calls = [
        ToolCall(
            name=call.function.name, arguments=_ARGUMENTS.validate_python(call.function.arguments)
        )
        for call in message.tool_calls or []
    ]
    text = message.content or ""
    if TOOL_CALL_TAG in text:  # Ollama couldn't parse the call and left the raw markup as text
        return ModelResponse(tool_calls=[*calls, _unreadable_call(text)])
    return ModelResponse(text=text, tool_calls=calls)


def _unreadable_call(raw: str) -> ToolCall:
    name = _TOOL_NAME.search(raw)
    return ToolCall(
        name=name.group(1) if name else "unknown",
        arguments={},
        parse_error=f"the tool call is not valid JSON: {raw.strip()[:MAX_RAW_CALL_CHARS]}",
    )
