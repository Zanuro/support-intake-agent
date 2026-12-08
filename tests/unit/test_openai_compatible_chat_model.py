"""OpenAI-compatible adapter (Groq by default): request/response mapping and error translation,
against an in-process `httpx.MockTransport` (no network)."""

import json

import httpx
import pytest
from pydantic import JsonValue, SecretStr

from intake_agent.llm import (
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
from intake_agent.llm.openai_compatible import OpenAICompatibleChatModel, provider_label

MODEL = "qwen/qwen3.8-27b"
BASE_URL = "https://llm.test/openai/v1"
KEY = "gsk_test_secret_key_123"
TOOL = ToolSpec(
    name="update_ticket",
    description="Propose ticket values.",
    parameters={
        "type": "object",
        "properties": {"order_number": {"type": "string", "description": "NG- and 6 digits"}},
    },
)
USER_HI = [ChatMessage(role=Role.USER, content="hi")]


def chat_reply(content=None, tool_calls=None):
    message: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"id": "chatcmpl-1", "model": MODEL, "choices": [{"index": 0, "message": message}]}


class StubServer:
    """Answers each request with the next scripted reply (dict → JSON 200, httpx.Response as is,
    exception → raised) and keeps every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.content]

    def model(self, *, api_key: str | None = KEY, **kwargs) -> OpenAICompatibleChatModel:
        client = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(self.handle))
        return OpenAICompatibleChatModel(
            client,
            model=MODEL,
            api_key=SecretStr(api_key) if api_key is not None else None,
            **kwargs,
        )


async def test_text_reply_is_returned_and_the_request_is_openai_chat_format():
    stub = StubServer(chat_reply("Hi! What's your order number?"))

    response = await stub.model(reasoning_effort="none").complete(
        [
            ChatMessage(role=Role.SYSTEM, content="Be brief."),
            ChatMessage(role=Role.USER, content="hi"),
        ],
        [TOOL],
    )

    assert response == ModelResponse(text="Hi! What's your order number?")
    [request] = stub.requests
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    [sent] = stub.bodies()
    assert sent["model"] == MODEL
    assert sent["reasoning_effort"] == "none"
    assert sent["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "hi"},
    ]
    assert sent["tools"] == [{"type": "function", "function": TOOL.model_dump()}]


def openai_call(name, arguments, call_id="call_1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


async def test_tool_calls_with_json_string_arguments_become_port_tool_calls():
    stub = StubServer(
        chat_reply(tool_calls=[openai_call("update_ticket", '{"order_number": "NG-123456"}')])
    )

    response = await stub.model().complete(USER_HI, [TOOL])

    assert response == ModelResponse(
        tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
    )


@pytest.mark.parametrize(
    "arguments",
    ['{"order_number": "NG-1', '["NG-123456"]'],
    ids=["broken-json", "not-an-object"],
)
async def test_unreadable_tool_call_arguments_become_a_malformed_call_not_an_error(arguments):
    """Like the Ollama adapter: the agent sends the parse error back to the model as a tool
    error."""
    stub = StubServer(chat_reply(tool_calls=[openai_call("update_ticket", arguments)]))

    response = await stub.model().complete(USER_HI, [TOOL])

    [call] = response.tool_calls
    assert (call.name, call.arguments) == ("update_ticket", {})
    assert call.parse_error is not None and "NG-" in call.parse_error


async def test_a_tool_call_the_server_rejected_as_malformed_becomes_a_malformed_call():
    """Groq validates the generated call itself and answers 400 `tool_use_failed` with the raw
    generation; that is the model's mistake to correct, not an outage."""
    failed = (
        "<tool_call>\n<function=update нов_ticket>\n<parameter=order_number>\nNG-123456\n"
        "</parameter>\n</function>\n</tool_call>"
    )
    body = {
        "error": {
            "message": "tool call validation failed: attempted to call tool 'update нов_ticket'",
            "type": "invalid_request_error",
            "code": "tool_use_failed",
            "failed_generation": failed,
        }
    }
    stub = StubServer(httpx.Response(400, json=body))

    response = await stub.model().complete(USER_HI, [TOOL])

    assert response.text == ""
    [call] = response.tool_calls
    assert call.arguments == {}
    assert call.parse_error is not None
    assert "tool call validation failed" in call.parse_error and "NG-123456" in call.parse_error


async def test_tool_round_trip_history_is_sent_with_matching_tool_call_ids():
    """The port keeps no call ids: each assistant call gets a stable id (same history → same ids,
    so a provider's prompt cache still matches) and the tool results that follow, in call order,
    answer them."""
    stub = StubServer(chat_reply("Thanks!"))
    first = ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})
    second = ToolCall(name="update_ticket", arguments={"urgency": "high"})

    await stub.model().complete(
        [
            ChatMessage(role=Role.SYSTEM, content="Be brief."),
            ChatMessage(role=Role.ASSISTANT, content="Hi, your order number?"),
            ChatMessage(role=Role.SYSTEM, content="Ticket state: nothing accepted yet."),
            ChatMessage(role=Role.USER, content="NG-123456, urgent"),
            ChatMessage(role=Role.ASSISTANT, tool_calls=[first, second]),
            ChatMessage(role=Role.TOOL, content='{"accepted": 1}', tool_name="update_ticket"),
            ChatMessage(role=Role.TOOL, content='{"accepted": 2}', tool_name="update_ticket"),
        ],
        [TOOL],
    )

    sent = stub.bodies()[0]["messages"]
    assert [m["role"] for m in sent] == [
        "system",
        "assistant",
        "system",
        "user",
        "assistant",
        "tool",
        "tool",
    ]
    calls = sent[4]["tool_calls"]
    assert [c["function"] for c in calls] == [
        {"name": "update_ticket", "arguments": '{"order_number":"NG-123456"}'},
        {"name": "update_ticket", "arguments": '{"urgency":"high"}'},
    ]
    assert all(c["type"] == "function" for c in calls)
    ids = [c["id"] for c in calls]
    assert len(set(ids)) == 2
    assert [(m["tool_call_id"], m["content"]) for m in sent[5:]] == [
        (ids[0], '{"accepted": 1}'),
        (ids[1], '{"accepted": 2}'),
    ]


async def test_request_timeout_is_reported_as_timeout():
    stub = StubServer(httpx.ReadTimeout("timed out"))

    with pytest.raises(ChatModelTimeoutError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "timeout"


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("[Errno 8] nodename nor servname provided"),
        httpx.RemoteProtocolError("Server disconnected without sending a response."),
        httpx.Response(500, json={"error": {"message": "Internal Server Error"}}),
        httpx.Response(503, text="<html>Service Unavailable</html>"),
    ],
    ids=["unreachable", "dropped-mid-answer", "server-error", "over-capacity"],
)
async def test_endpoint_unreachable_or_failing_is_reported_as_unavailable(failure):
    stub = StubServer(failure)

    with pytest.raises(ChatModelUnavailableError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "unavailable"
    assert BASE_URL in str(raised.value)


async def test_unknown_model_is_reported_as_model_not_found_with_the_setting_to_change():
    body = {
        "error": {
            "message": f"The model `{MODEL}` does not exist or you do not have access to it.",
            "type": "invalid_request_error",
            "code": "model_not_found",
        }
    }
    stub = StubServer(httpx.Response(404, json=body))

    with pytest.raises(ModelNotFoundError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "model_not_found"
    assert MODEL in str(raised.value) and "INTAKE_LLM_MODEL" in str(raised.value)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json={"id": "x", "model": MODEL}),  # no choices
        httpx.Response(200, json={"id": "x", "choices": []}),
        httpx.Response(400, json={"error": {"message": "context_length_exceeded"}}),
        httpx.Response(400, text="bad request"),
    ],
    ids=["not-json", "no-choices", "empty-choices", "request-refused", "refused-not-json"],
)
async def test_unusable_answer_is_reported_as_a_bad_response(reply):
    stub = StubServer(reply)

    with pytest.raises(BadModelResponseError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "bad_response"


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_key_is_an_auth_error_naming_the_setting_never_the_key(status):
    body = {"error": {"message": f"Incorrect API key provided: {KEY}", "code": "invalid_api_key"}}
    stub = StubServer(httpx.Response(status, json=body))

    with pytest.raises(ChatModelAuthError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "auth_failed"
    assert "INTAKE_LLM_API_KEY" in str(raised.value)
    assert KEY not in str(raised.value)


def too_many_requests(**headers):
    body = {"error": {"message": "Rate limit reached for model on tokens per minute (TPM)"}}
    return httpx.Response(429, json=body, headers=headers)


@pytest.mark.parametrize(
    ("headers", "retry_after_s"),
    [({"retry-after": "7"}, 7.0), ({"retry-after": "2.5"}, 2.5), ({}, None)],
    ids=["seconds", "fractional", "no-header"],
)
async def test_too_many_requests_is_rate_limited_with_the_wait_the_server_asked_for(
    headers, retry_after_s
):
    stub = StubServer(too_many_requests(**headers))

    with pytest.raises(RateLimitedError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "rate_limited"
    assert raised.value.retry_after_s == retry_after_s
    assert "Rate limit reached" in str(raised.value)


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500, json={"error": {"message": f"bad header Bearer {KEY}"}}),
        httpx.Response(400, json={"error": {"message": f"key {KEY} is malformed"}}),
        httpx.Response(404, text=f"no such model for {KEY}"),
        httpx.Response(429, text=f"slow down {KEY}"),
        httpx.ConnectError(f"proxy refused Bearer {KEY}"),
        httpx.Response(200, text=f"<html>{KEY}</html>"),
    ],
    ids=["server-error", "refused", "not-found", "rate-limited", "unreachable", "not-json"],
)
async def test_the_api_key_never_appears_in_an_error_message(failure):
    stub = StubServer(failure)

    with pytest.raises(ChatModelError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert KEY not in str(raised.value)


SUMMARY_SCHEMA: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}
SUMMARY_MESSAGES = [
    ChatMessage(role=Role.SYSTEM, content="Summarise."),
    ChatMessage(role=Role.USER, content="…"),
]


async def test_structured_answer_is_constrained_to_the_json_schema_and_returned_as_raw_text():
    stub = StubServer(chat_reply('{"summary": "Tent pole snapped."}'))

    raw = await stub.model(reasoning_effort="none").complete_json(SUMMARY_MESSAGES, SUMMARY_SCHEMA)

    assert raw == ModelResponse(text='{"summary": "Tent pole snapped."}')  # the caller validates
    [sent] = stub.bodies()
    assert sent["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "answer", "strict": True, "schema": SUMMARY_SCHEMA},
    }
    assert sent["reasoning_effort"] == "none"
    assert "tools" not in sent
    assert sent["messages"] == [
        {"role": "system", "content": "Summarise."},
        {"role": "user", "content": "…"},
    ]


def json_schema_unsupported():
    """What Groq answers for a model without structured outputs (seen with allam-2-7b)."""
    body = {
        "error": {
            "message": "This model does not support response format `json_schema`. See supported "
            "models at https://console.groq.com/docs/structured-outputs#supported-models",
            "type": "invalid_request_error",
            "param": "response_format",
        }
    }
    return httpx.Response(400, json=body)


async def test_without_json_schema_support_the_schema_goes_into_the_prompt_in_json_mode():
    stub = StubServer(
        json_schema_unsupported(),
        chat_reply('{"summary": "first"}'),
        chat_reply('{"summary": "second"}'),
    )
    model = stub.model()

    first = await model.complete_json(SUMMARY_MESSAGES, SUMMARY_SCHEMA)
    second = await model.complete_json(SUMMARY_MESSAGES, SUMMARY_SCHEMA)

    assert (first.text, second.text) == ('{"summary": "first"}', '{"summary": "second"}')
    refused, fallback, remembered = stub.bodies()  # json_schema is not tried again
    assert refused["response_format"]["type"] == "json_schema"
    for sent in (fallback, remembered):
        assert sent["response_format"] == {"type": "json_object"}
        *conversation, instruction = sent["messages"]
        assert conversation == refused["messages"]
        assert instruction["role"] == "system"
        assert "JSON" in instruction["content"]
        assert json.dumps(SUMMARY_SCHEMA) in instruction["content"]


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.ReadTimeout("timed out"), ChatModelTimeoutError),
        (httpx.ConnectError("Connection refused"), ChatModelUnavailableError),
        (httpx.Response(404, json={"error": {"message": "no such model"}}), ModelNotFoundError),
        (too_many_requests(**{"retry-after": "3"}), RateLimitedError),
        (httpx.Response(200, json={"choices": []}), BadModelResponseError),
    ],
    ids=["timeout", "unreachable", "unknown-model", "rate-limited", "no-choices"],
)
async def test_structured_call_failures_are_translated_to_port_errors(failure, error):
    stub = StubServer(failure)

    with pytest.raises(error):
        await stub.model().complete_json(SUMMARY_MESSAGES, SUMMARY_SCHEMA)


def models_listing(*ids):
    return {"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}


async def test_readiness_check_passes_when_the_endpoint_serves_the_model():
    stub = StubServer(models_listing("openai/gpt-oss-20b", MODEL))

    await stub.model().check_ready()  # no error

    [request] = stub.requests
    assert (request.method, str(request.url)) == ("GET", f"{BASE_URL}/models")
    assert request.headers["authorization"] == f"Bearer {KEY}"


async def test_readiness_check_names_the_setting_and_the_served_models_for_an_unknown_model():
    stub = StubServer(models_listing("openai/gpt-oss-20b", "whisper-large-v3-turbo"))

    with pytest.raises(ModelNotFoundError) as raised:
        await stub.model().check_ready()

    message = str(raised.value)
    assert MODEL in message and "INTAKE_LLM_MODEL" in message
    assert "openai/gpt-oss-20b" in message


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.Response(401, json={"error": {"message": "Invalid API Key"}}), ChatModelAuthError),
        (httpx.ConnectError("Connection refused"), ChatModelUnavailableError),
        (httpx.ConnectTimeout("timed out"), ChatModelTimeoutError),
        (httpx.Response(200, text="<html>login</html>"), BadModelResponseError),
    ],
    ids=["bad-key", "unreachable", "timeout", "not-a-listing"],
)
async def test_readiness_check_failures_are_translated_to_port_errors(failure, error):
    stub = StubServer(failure)

    with pytest.raises(error) as raised:
        await stub.model().check_ready()

    assert KEY not in str(raised.value)


async def test_without_a_key_no_authorization_header_is_sent():
    """Local OpenAI-compatible servers (LM Studio, vLLM, Ollama's /v1) need no key."""
    stub = StubServer(models_listing(MODEL), chat_reply("hi"))
    model = stub.model(api_key=None)

    await model.check_ready()
    await model.complete(USER_HI, [TOOL])

    assert all("authorization" not in r.headers for r in stub.requests)
    assert "reasoning_effort" not in stub.bodies()[0]  # not configured → not sent


@pytest.mark.parametrize(
    ("base_url", "label"),
    [
        ("https://api.groq.com/openai/v1", "groq"),
        ("http://localhost:1234/v1", "openai_compatible"),
        ("https://openrouter.ai/api/v1", "openai_compatible"),
    ],
)
def test_the_recorded_model_id_names_the_provider_and_the_model(base_url, label):
    assert provider_label(base_url) == label
    stub = StubServer()

    assert stub.model(provider=label).model_id == f"{label}:{MODEL}"


async def test_the_account_id_in_a_rate_limit_message_is_not_kept():
    """Groq names the organization in its 429 text; records (and published samples) keep the
    useful part only."""
    said = (
        "Rate limit reached for model `qwen/qwen3.8-27b` in organization `org_01fakefakefake` "
        "service tier `on_demand` on input tokens per minute (ITPM): Limit 7000, Used 5903."
    )
    stub = StubServer(httpx.Response(429, json={"error": {"message": said}}))

    with pytest.raises(RateLimitedError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert "org_01fakefakefake" not in str(raised.value)
    assert "input tokens per minute (ITPM): Limit 7000" in str(raised.value)


async def test_gpt_oss_reasoning_text_next_to_a_tool_call_is_never_part_of_the_reply():
    """gpt-oss on Groq answers with a `reasoning` field (seen live, TASK-022); it is the model's
    private thinking and must never reach the customer."""
    reply = chat_reply(
        tool_calls=[
            {
                "id": "fc_1",
                "type": "function",
                "function": {"name": "update_ticket", "arguments": '{"order_number":"NG-123456"}'},
            }
        ]
    )
    reply["choices"][0]["message"]["reasoning"] = "Need to call update_ticket with order_number."
    stub = StubServer(reply)

    response = await stub.model(reasoning_effort="low").complete(USER_HI, [TOOL])

    assert response == ModelResponse(
        tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
    )
    assert stub.bodies()[0]["reasoning_effort"] == "low"


async def test_gpt_oss_reasoning_text_is_not_part_of_the_summary_answer():
    reply = chat_reply('{"summary": "Tent pole snapped."}')
    reply["choices"][0]["message"]["reasoning"] = "We need to produce JSON with summary."
    stub = StubServer(reply)

    answer = await stub.model(reasoning_effort="low").complete_json(
        SUMMARY_MESSAGES, SUMMARY_SCHEMA
    )

    assert answer == ModelResponse(text='{"summary": "Tent pole snapped."}')


def cut_off(reply: dict) -> dict:
    reply["choices"][0]["finish_reason"] = "length"
    return reply


async def test_a_reply_the_endpoint_stopped_at_its_output_limit_is_a_bad_response():
    """finish_reason "length": the text ends mid-word ("¿En qué puedo ayud", seen live on the
    fallback model, TASK-053); the agent retries instead of showing it."""
    stub = StubServer(cut_off(chat_reply("Muy bien, gracias. ¿En qué puedo ayud")))

    with pytest.raises(BadModelResponseError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert "cut off" in str(raised.value)
    assert "ayud" not in str(raised.value)  # the customer-facing text is not copied into logs


async def test_a_summary_answer_stopped_at_the_output_limit_is_a_bad_response():
    stub = StubServer(cut_off(chat_reply('{"summary": "Tent pole sna')))

    with pytest.raises(BadModelResponseError):
        await stub.model().complete_json(SUMMARY_MESSAGES, SUMMARY_SCHEMA)


@pytest.mark.parametrize("finish_reason", ["stop", "tool_calls", None])
async def test_a_reply_that_finished_normally_is_returned(finish_reason):
    reply = chat_reply("What's your order number?")
    reply["choices"][0]["finish_reason"] = finish_reason
    stub = StubServer(reply)

    response = await stub.model().complete(USER_HI, [TOOL])

    assert response.text == "What's your order number?"
