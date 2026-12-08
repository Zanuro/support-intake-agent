"""Ollama adapter: request/response mapping and error translation, against a stub HTTP transport.

The adapter gets a real `ollama.AsyncClient` whose httpx transport is an in-process stub, so these
tests exercise the vendor client's own parsing and exceptions without any network.
"""

import json

import httpx
import pytest
from ollama import AsyncClient

from intake_agent.config import Settings
from intake_agent.llm import (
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
from intake_agent.llm.ollama_adapter import OllamaChatModel

MODEL = "qwen3:8b"
TOOL = ToolSpec(
    name="update_ticket",
    description="Propose ticket values.",
    parameters={
        "type": "object",
        "properties": {"order_number": {"type": "string", "description": "NG- and 6 digits"}},
    },
)


def chat_reply(content="", tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"model": MODEL, "message": message, "done": True}


class StubOllama:
    """Answers each request with the next scripted reply (dict → JSON 200, exception → raised)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content) if request.content else {})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)

    def model(self, **kwargs):
        client = AsyncClient(host="http://ollama.test", transport=httpx.MockTransport(self.handle))
        return OllamaChatModel(client, model=MODEL, **kwargs)


async def test_text_reply_is_returned_and_the_request_uses_the_model_with_thinking_off():
    stub = StubOllama(chat_reply("Hi! What's your order number?"))

    response = await stub.model(keep_alive="10m").complete(
        [
            ChatMessage(role=Role.SYSTEM, content="Be brief."),
            ChatMessage(role=Role.USER, content="hi"),
        ],
        [TOOL],
    )

    assert response == ModelResponse(text="Hi! What's your order number?")
    [sent] = stub.requests
    assert sent["model"] == MODEL
    assert sent["think"] is False
    assert sent["keep_alive"] == "10m"
    assert [(m["role"], m["content"]) for m in sent["messages"]] == [
        ("system", "Be brief."),
        ("user", "hi"),
    ]
    assert sent["tools"][0]["function"]["name"] == "update_ticket"
    properties = sent["tools"][0]["function"]["parameters"]["properties"]
    assert properties["order_number"]["description"] == "NG- and 6 digits"


async def test_tool_calls_in_the_reply_become_port_tool_calls():
    call = {"function": {"name": "update_ticket", "arguments": {"order_number": "NG-123456"}}}
    stub = StubOllama(chat_reply(tool_calls=[call]))

    response = await stub.model().complete(
        [ChatMessage(role=Role.USER, content="NG-123456")], [TOOL]
    )

    assert response == ModelResponse(
        tool_calls=[ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})]
    )


async def test_tool_round_trip_history_is_sent_and_a_late_system_note_goes_as_user_text():
    """Ollama hoists every system message into the leading system block; a per-turn note sent
    with the system role would move to the front and change the cached prompt prefix."""
    stub = StubOllama(chat_reply("Thanks!"))
    call = ToolCall(name="update_ticket", arguments={"order_number": "NG-123456"})

    await stub.model().complete(
        [
            ChatMessage(role=Role.SYSTEM, content="Be brief."),
            ChatMessage(role=Role.ASSISTANT, content="Hi, your order number?"),
            ChatMessage(role=Role.SYSTEM, content="Ticket state: nothing accepted yet."),
            ChatMessage(role=Role.USER, content="NG-123456"),
            ChatMessage(role=Role.ASSISTANT, tool_calls=[call]),
            ChatMessage(role=Role.TOOL, content='{"accepted": {}}', tool_name="update_ticket"),
        ],
        [TOOL],
    )

    sent = stub.requests[0]["messages"]
    assert [m["role"] for m in sent] == ["system", "assistant", "user", "user", "assistant", "tool"]
    assert sent[2]["content"] == "Ticket state: nothing accepted yet."
    assert sent[4]["tool_calls"] == [
        {"function": {"name": "update_ticket", "arguments": {"order_number": "NG-123456"}}}
    ]
    assert (sent[5]["tool_name"], sent[5]["content"]) == ("update_ticket", '{"accepted": {}}')


USER_HI = [ChatMessage(role=Role.USER, content="hi")]


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("Connection refused"),
        httpx.RemoteProtocolError("Server disconnected without sending a response."),
    ],
    ids=["not-running", "dropped-mid-answer"],
)
async def test_ollama_not_reachable_is_reported_as_unavailable(failure):
    stub = StubOllama(failure)

    with pytest.raises(ChatModelUnavailableError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "unavailable"


async def test_request_timeout_is_reported_as_timeout():
    stub = StubOllama(httpx.ReadTimeout("timed out"))

    with pytest.raises(ChatModelTimeoutError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "timeout"


async def test_model_not_pulled_is_reported_with_the_pull_command():
    stub = StubOllama(httpx.Response(404, json={"error": "model 'qwen3:8b' not found"}))

    with pytest.raises(ModelNotFoundError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "model_not_found"
    assert "ollama pull qwen3:8b" in str(raised.value)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500, json={"error": "error parsing tool call: raw='{\"name\": update'"}),
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json={"model": MODEL, "done": True}),  # no message
    ],
    ids=["server-error", "not-json", "no-message"],
)
async def test_unusable_server_answer_is_reported_as_a_bad_response(reply):
    stub = StubOllama(reply)

    with pytest.raises(BadModelResponseError) as raised:
        await stub.model().complete(USER_HI, [TOOL])

    assert raised.value.kind == "bad_response"


async def test_tool_call_markup_left_in_the_text_becomes_a_malformed_call_not_a_reply():
    """When the model writes broken JSON inside <tool_call>, Ollama can't parse it and leaves the
    raw markup in the content; it must never reach the customer as a reply."""
    broken = (
        '<tool_call>\n{"name": "update_ticket", "arguments": {"order_number": "NG-1}\n</tool_call>'
    )
    stub = StubOllama(chat_reply(broken))

    response = await stub.model().complete(USER_HI, [TOOL])

    assert response.text == ""
    [call] = response.tool_calls
    assert call.arguments == {}
    assert call.parse_error is not None and "NG-1" in call.parse_error


def tags(*names):
    return {"models": [{"name": name, "model": name} for name in names]}


async def test_readiness_check_names_the_pull_command_when_the_model_is_not_pulled():
    stub = StubOllama(tags("llama3.1:8b"))

    with pytest.raises(ModelNotFoundError) as raised:
        await stub.model().check_ready()

    assert "ollama pull qwen3:8b" in str(raised.value)


async def test_readiness_check_names_the_serve_command_when_ollama_is_not_running():
    stub = StubOllama(httpx.ConnectError("Connection refused"))

    with pytest.raises(ChatModelUnavailableError) as raised:
        await stub.model().check_ready()

    assert "ollama serve" in str(raised.value)


@pytest.mark.parametrize(
    ("configured", "pulled"),
    [("qwen3:8b", "qwen3:8b"), ("llama3.1", "llama3.1:latest")],
    ids=["exact-tag", "untagged-means-latest"],
)
async def test_readiness_check_passes_when_the_model_is_pulled(configured, pulled):
    stub = StubOllama(tags("nomic-embed-text:latest", pulled))
    client = AsyncClient(host="http://ollama.test", transport=httpx.MockTransport(stub.handle))

    await OllamaChatModel(client, model=configured).check_ready()  # no error


SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}


async def test_structured_answer_is_constrained_to_the_schema_and_returned_as_raw_text():
    stub = StubOllama(chat_reply('{"summary": "Tent pole snapped."}'))

    raw = await stub.model(keep_alive="10m").complete_json(
        [
            ChatMessage(role=Role.SYSTEM, content="Summarise."),
            ChatMessage(role=Role.USER, content="…"),
        ],
        SUMMARY_SCHEMA,
    )

    assert raw == ModelResponse(text='{"summary": "Tent pole snapped."}')  # the caller validates
    [sent] = stub.requests
    assert sent["format"] == SUMMARY_SCHEMA  # Ollama constrains decoding to this JSON schema
    assert sent["think"] is False
    assert sent["keep_alive"] == "10m"
    assert "tools" not in sent or not sent["tools"]
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.ReadTimeout("timed out"), ChatModelTimeoutError),
        (httpx.ConnectError("Connection refused"), ChatModelUnavailableError),
        (httpx.Response(404, json={"error": "model 'qwen3:8b' not found"}), ModelNotFoundError),
    ],
    ids=["timeout", "unreachable", "not-pulled"],
)
async def test_structured_call_failures_are_translated_to_port_errors(failure, error):
    stub = StubOllama(failure)

    with pytest.raises(error):
        await stub.model().complete_json([ChatMessage(role=Role.USER, content="…")], SUMMARY_SCHEMA)


async def test_voice_stream_previews_text_and_returns_all_tool_calls():
    first = {**chat_reply("Could you "), "done": False}
    last = chat_reply("confirm?")
    stub = StubOllama(httpx.Response(200, text="\n".join(map(json.dumps, [first, last]))))
    seen = []
    response = await stub.model().complete_stream([], [TOOL], seen.append)
    assert response.text == "Could you confirm?"
    assert seen == ["Could you ", "Could you confirm?"]
    assert stub.requests[0]["stream"]


async def test_every_request_sets_the_context_size_so_long_conversations_are_not_cut():
    """Ollama's default context (4096 tokens on qwen3:8b) silently drops the oldest messages of
    a long conversation; the same size on every call also avoids reloading the model
    (TASK-051)."""
    streamed = httpx.Response(200, text=json.dumps(chat_reply("ok")))
    stub = StubOllama(chat_reply("ok"), chat_reply("{}"), streamed)
    model = stub.model(num_ctx=16384)
    message = [ChatMessage(role=Role.USER, content="hi")]

    await model.complete(message, [TOOL])
    await model.complete_json(message, SUMMARY_SCHEMA)
    await model.complete_stream(message, [TOOL], lambda _: None)

    assert [sent["options"]["num_ctx"] for sent in stub.requests] == [16384, 16384, 16384]


def test_the_default_context_fits_a_worst_case_conversation():
    """20 customer messages of the web limit (1000 characters) measured 9,974 prompt tokens on
    qwen3:8b; the tool loop adds results on top."""
    assert Settings().ollama_num_ctx >= 16384
