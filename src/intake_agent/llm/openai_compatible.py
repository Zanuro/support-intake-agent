"""OpenAI-compatible ChatModel adapter (PRD 002 ADR-H): any `/chat/completions` endpoint with
tool calling — Groq by default, also OpenRouter, vLLM, LM Studio or Ollama's `/v1`.

Maps port messages and tools to the OpenAI chat format and the reply back to a `ModelResponse`.
"""

import json
import re
from collections import deque
from collections.abc import Sequence

import httpx
from pydantic import BaseModel, Field, JsonValue, SecretStr, TypeAdapter, ValidationError

from intake_agent.llm.port import (
    BadModelResponseError,
    ChatMessage,
    ChatModelAuthError,
    ChatModelError,
    ChatModelTimeoutError,
    ChatModelUnavailableError,
    ModelNotFoundError,
    ModelResponse,
    RateLimitedError,
    Role,
    ToolCall,
    ToolSpec,
)
from intake_agent.redaction import redact

_ARGUMENTS = TypeAdapter(dict[str, JsonValue])
HTTP_BAD_REQUEST = 400
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500
MAX_ERROR_CHARS = 300
SCHEMA_NAME = "answer"
MAX_LISTED_MODELS = 20
GENERIC_PROVIDER = "openai_compatible"
GROQ_PROVIDER = "groq"
GROQ_HOST = "groq.com"
TOOL_USE_FAILED = "tool_use_failed"  # Groq: the generated tool call failed its own validation
# The endpoint stopped at its output limit: the text ends mid-word (TASK-053).
CUT_OFF = "length"
# The tool name in a raw generation: Qwen XML (`<function=NAME>`) or JSON (`"name": "NAME"`).
_TOOL_NAME = re.compile(r'<function=([^>\s]+)>|"name"\s*:\s*"([^"]*)"')
MAX_RAW_CALL_CHARS = 300


class _Function(BaseModel):
    name: str
    arguments: str


class _ToolCall(BaseModel):
    function: _Function


class _Message(BaseModel):
    content: str | None = None
    tool_calls: list[_ToolCall] | None = None


class _Choice(BaseModel):
    message: _Message
    finish_reason: str | None = None


class _Completion(BaseModel):
    choices: list[_Choice] = Field(min_length=1)


class _ListedModel(BaseModel):
    id: str


class _ModelListing(BaseModel):
    data: list[_ListedModel]


class _ErrorDetail(BaseModel):
    message: str = ""
    code: str | None = None
    param: str | None = None
    failed_generation: str | None = None


class _ErrorBody(BaseModel):
    error: _ErrorDetail


class OpenAICompatibleChatModel:
    def __init__(
        self,
        client: httpx.AsyncClient,
        model: str,
        *,
        api_key: SecretStr | None = None,
        reasoning_effort: str | None = None,
        provider: str = GENERIC_PROVIDER,
        model_setting: str = "INTAKE_LLM_MODEL",
    ) -> None:
        """`model_setting`: the setting a "model not served" message tells the owner to fix."""
        self._client = client
        self._model_setting = model_setting
        self._model = model
        self._provider = provider
        self._api_key = api_key
        self._reasoning_effort = reasoning_effort
        self._json_schema_supported = True  # until the endpoint says otherwise

    @property
    def model_id(self) -> str:
        """`<provider>:<model>`, e.g. `groq:qwen/qwen3.8-27b`: a hosted model name alone doesn't
        say where it ran."""
        return f"{self._provider}:{self._model}"

    async def check_ready(self) -> None:
        """Startup check: the endpoint answers, accepts the key and serves the configured model."""
        listing = self._parse(await self._send("GET", "models"), _ModelListing)
        served = sorted(model.id for model in listing.data)
        if self._model not in served:
            shown = ", ".join(served[:MAX_LISTED_MODELS]) or "none"
            raise ModelNotFoundError(
                f"Model {self._model} is not served by {self._base_url}. Fix: set "
                f"{self._model_setting} to one of: {shown}"
            )

    async def complete(
        self, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> ModelResponse:
        body = self._body(messages)
        body["tools"] = [{"type": "function", "function": tool.model_dump()} for tool in tools]
        response = await self._send("POST", "chat/completions", body)
        error = _error_detail(response)
        if response.status_code == HTTP_BAD_REQUEST and error.code == TOOL_USE_FAILED:
            return ModelResponse(tool_calls=[_unreadable_call(error)])  # the model's mistake
        return to_model_response(self._finished(response).message)

    async def complete_json(
        self, messages: Sequence[ChatMessage], schema: dict[str, JsonValue]
    ) -> ModelResponse:
        """Structured output: `response_format` `json_schema` (strict) constrains the answer. A
        model without it (400 naming `response_format`) gets JSON mode with the schema in the
        prompt instead, from then on; the caller validates the answer either way."""
        if self._json_schema_supported:
            body = self._body(messages)
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": schema},
            }
            response = await self._send("POST", "chat/completions", body)
            if not _refused_response_format(response):
                return self._json_answer(response)
            self._json_schema_supported = False
        body = self._body([*messages, _schema_instruction(schema)])
        body["response_format"] = {"type": "json_object"}
        return self._json_answer(await self._send("POST", "chat/completions", body))

    def _json_answer(self, response: httpx.Response) -> ModelResponse:
        """The answer's content only (gpt-oss's `reasoning` next to it is never read)."""
        return ModelResponse(text=self._finished(response).message.content or "")

    def _finished(self, response: httpx.Response) -> _Choice:
        """The answer, unless the endpoint cut it off at its output limit: a reply ending
        mid-word must not reach the customer (the agent retries a bad response)."""
        choice = self._parse(response, _Completion).choices[0]
        if choice.finish_reason == CUT_OFF:
            raise BadModelResponseError(
                f"the answer from {self._base_url} was cut off at its output limit "
                "(finish_reason length)"
            )
        return choice

    def _body(self, messages: Sequence[ChatMessage]) -> dict[str, JsonValue]:
        body: dict[str, JsonValue] = {
            "model": self._model,
            "messages": to_openai_messages(messages),
        }
        if self._reasoning_effort is not None:
            body["reasoning_effort"] = self._reasoning_effort
        return body

    async def _send(
        self, method: str, path: str, body: dict[str, JsonValue] | None = None
    ) -> httpx.Response:
        """One HTTP request; transport failures → the port's errors. The key goes only into the
        Authorization header and never into a message."""
        try:
            return await self._client.request(method, path, json=body, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise ChatModelTimeoutError(
                f"no answer from {self._base_url} in time ({type(exc).__name__})"
            ) from exc
        except httpx.TransportError as exc:
            raise ChatModelUnavailableError(
                self._redact(
                    f"The model endpoint {self._base_url} is not reachable ({exc}). Check the "
                    "network and INTAKE_LLM_BASE_URL."
                )
            ) from exc

    def _parse[T: BaseModel](self, response: httpx.Response, shape: type[T]) -> T:
        if not response.is_success:
            raise self._status_error(response)
        try:
            return shape.model_validate_json(response.content)
        except ValidationError as exc:
            raise BadModelResponseError(
                self._redact(f"unreadable answer from {self._base_url}: {exc}")
            ) from exc

    def _status_error(self, response: httpx.Response) -> ChatModelError:
        status = response.status_code
        said = _error_detail(response).message or response.text
        detail = self._redact(f"HTTP {status}: {said.strip()[:MAX_ERROR_CHARS]}")
        if status in (HTTP_UNAUTHORIZED, HTTP_FORBIDDEN):  # the server's words may quote the key
            return ChatModelAuthError(
                f"{self._base_url} rejected the API key (HTTP {status}). Fix: set "
                "INTAKE_LLM_API_KEY to a valid key for this endpoint."
            )
        if status == HTTP_TOO_MANY_REQUESTS:
            return RateLimitedError(
                f"{self._base_url} is rate limiting us ({detail})",
                retry_after_s=_seconds(response.headers.get("retry-after")),
            )
        if status == HTTP_NOT_FOUND:
            return ModelNotFoundError(
                f"Model {self._model} is not available at {self._base_url} ({detail}). Fix: set "
                f"{self._model_setting} to a model this endpoint serves."
            )
        if status >= HTTP_SERVER_ERROR:
            return ChatModelUnavailableError(
                f"{self._base_url} is failing or over capacity ({detail})"
            )
        return BadModelResponseError(f"{self._base_url} refused the request ({detail})")

    @property
    def _base_url(self) -> str:
        return str(self._client.base_url).rstrip("/")

    def _headers(self) -> dict[str, str]:
        if self._api_key is None:
            return {}
        return {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}

    def _redact(self, text: str) -> str:
        """Belt and braces: a server or library echoing the key never carries it further; an
        account id the server names is dropped too (records may be shared)."""
        return redact(text, self._api_key)


def _refused_response_format(response: httpx.Response) -> bool:
    return (
        response.status_code == HTTP_BAD_REQUEST
        and _error_detail(response).param == "response_format"
    )


def _schema_instruction(schema: dict[str, JsonValue]) -> ChatMessage:
    """JSON mode only promises some JSON object, so the prompt carries the schema."""
    return ChatMessage(
        role=Role.SYSTEM,
        content=f"Answer with one JSON object that matches this JSON schema: {json.dumps(schema)}",
    )


def _seconds(retry_after: str | None) -> float | None:
    """A Retry-After in seconds; the HTTP-date form (or nothing) gives None."""
    try:
        return float(retry_after) if retry_after is not None else None
    except ValueError:
        return None


def _error_detail(response: httpx.Response) -> _ErrorDetail:
    """The OpenAI-style error object of a failed response (empty when the body isn't one)."""
    if response.is_success:
        return _ErrorDetail()
    try:
        return _ErrorBody.model_validate_json(response.content).error
    except ValidationError:
        return _ErrorDetail()


def provider_label(base_url: str) -> str:
    """The provider part of the recorded model id: `groq` for Groq, else `openai_compatible`."""
    host = httpx.URL(base_url).host
    is_groq = host == GROQ_HOST or host.endswith(f".{GROQ_HOST}")
    return GROQ_PROVIDER if is_groq else GENERIC_PROVIDER


def to_openai_messages(messages: Sequence[ChatMessage]) -> list[JsonValue]:
    """Port messages → OpenAI chat messages.

    The port carries no tool-call ids, so each assistant call gets one from its position
    (`call_<message>_<n>`: the same history always gets the same ids) and the tool results that
    follow answer them in call order, which is how the agent appends them.
    """
    sent: list[JsonValue] = []
    pending: deque[str] = deque()
    for index, message in enumerate(messages):
        entry: dict[str, JsonValue] = {"role": message.role.value, "content": message.content}
        if message.tool_calls:
            ids = [f"call_{index}_{n}" for n in range(len(message.tool_calls))]
            pending = deque(ids)
            entry["tool_calls"] = [
                _to_openai_call(call_id, call)
                for call_id, call in zip(ids, message.tool_calls, strict=True)
            ]
        if message.role is Role.TOOL:
            entry["tool_call_id"] = pending.popleft() if pending else f"call_{index}"
        sent.append(entry)
    return sent


def _to_openai_call(call_id: str, call: ToolCall) -> dict[str, JsonValue]:
    arguments = json.dumps(call.arguments, separators=(",", ":"), ensure_ascii=False)
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": call.name, "arguments": arguments},
    }


def to_model_response(message: _Message) -> ModelResponse:
    """The reply message → port response; arguments arrive as a JSON string."""
    calls = [_to_tool_call(call.function) for call in message.tool_calls or []]
    return ModelResponse(text=message.content or "", tool_calls=calls)


def _to_tool_call(function: _Function) -> ToolCall:
    try:
        arguments = _ARGUMENTS.validate_json(function.arguments)
    except ValidationError:
        raw = function.arguments.strip()[:MAX_RAW_CALL_CHARS]
        problem = f"the tool call arguments are not a valid JSON object: {raw}"
        return ToolCall(name=function.name, arguments={}, parse_error=problem)
    return ToolCall(name=function.name, arguments=arguments)


def _unreadable_call(error: _ErrorDetail) -> ToolCall:
    raw = (error.failed_generation or "").strip()
    name = _TOOL_NAME.search(raw)
    return ToolCall(
        name=next((group for group in name.groups() if group), "unknown") if name else "unknown",
        arguments={},
        parse_error=f"{error.message}: {raw[:MAX_RAW_CALL_CHARS]}",
    )
