"""UpstashMemoryStore (PRD 005): the web demo's memory, Upstash Redis over its REST API (httpx, no
SDK). The network is an `httpx.MockTransport` playing a tiny Redis."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory import MemoryBadDataError, MemoryUnavailableError, Retention
from intake_agent.memory.upstash import UpstashMemoryStore

URL = "https://fake-memory.upstash.io"
TOKEN = "fake-upstash-token-0000"
NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
KEY = "intake:memory:" + "a" * 64
OTHER = "intake:memory:" + "b" * 64


def note(conversation_id="c-1", closed_at=NOW):
    return MemoryEntry(
        conversation_id=conversation_id,
        closed_at=closed_at,
        status="complete",
        ticket_id="TKT-2H5MV2",
        issue="The tent pole snapped",
    )


class FakeRedis:
    """Answers MGET on `/` and a pipeline of SET … EX on `/pipeline`, like Upstash's REST API."""

    def __init__(self):
        self.values: dict[str, str] = {}
        self.expiry: dict[str, int] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "Unauthorized"})
        body = json.loads(request.content)
        if request.url.path == "/pipeline":
            replies = []
            for command in body:
                assert command[0] == "SET" and command[3] == "EX"
                self.values[command[1]] = command[2]
                self.expiry[command[1]] = int(command[4])
                replies.append({"result": "OK"})
            return httpx.Response(200, json=replies)
        assert body[0] == "MGET"
        return httpx.Response(200, json={"result": [self.values.get(k) for k in body[1:]]})


def store_on(handler, retention=None, token=TOKEN):
    return UpstashMemoryStore(
        URL,
        SecretStr(token),
        retention=retention or Retention(),
        transport=httpx.MockTransport(handler),
    )


async def test_a_remembered_note_is_recalled():
    redis = FakeRedis()

    await store_on(redis).remember(note(), [KEY, OTHER])

    assert await store_on(redis).recall([KEY]) == [note()]
    assert await store_on(redis).recall(["intake:memory:" + "c" * 64]) == []


async def test_notes_are_set_with_the_retention_as_expiry_and_the_token_as_bearer():
    redis = FakeRedis()

    await store_on(redis, Retention(max_age=timedelta(days=30))).remember(note(), [KEY])

    assert redis.expiry[KEY] == 30 * 24 * 3600
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in redis.requests)


async def test_a_key_keeps_the_newest_notes():
    redis = FakeRedis()
    store = store_on(redis, Retention(keep=2))
    for day in range(3):
        await store.remember(note(f"c-{day}", NOW + timedelta(days=day)), [KEY])

    assert [n.conversation_id for n in await store.recall([KEY])] == ["c-2", "c-1"]


async def test_no_keys_makes_no_request():
    redis = FakeRedis()

    assert await store_on(redis).recall([]) == []
    assert redis.requests == []


def failing_with(response_or_error):
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(response_or_error, Exception):
            raise response_or_error
        return response_or_error

    return handler


UNAVAILABLE = [
    pytest.param(httpx.ReadTimeout("timed out"), id="timeout"),
    pytest.param(httpx.ConnectError("no route"), id="connection"),
    pytest.param(httpx.Response(503, text="busy"), id="http-503"),
    pytest.param(httpx.Response(401, json={"error": "Unauthorized"}), id="http-401"),
    pytest.param(httpx.Response(400, json={"error": "ERR wrong number of args"}), id="refused"),
]


@pytest.mark.parametrize("failure", UNAVAILABLE)
async def test_a_store_that_fails_is_unavailable(failure):
    store = store_on(failing_with(failure))

    with pytest.raises(MemoryUnavailableError) as recall_error:
        await store.recall([KEY])
    with pytest.raises(MemoryUnavailableError):
        await store.remember(note(), [KEY])
    assert TOKEN not in str(recall_error.value)


async def test_a_refused_command_in_a_pipeline_is_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pipeline":
            return httpx.Response(200, json=[{"error": "OOM command not allowed"}])
        return httpx.Response(200, json={"result": [None]})

    with pytest.raises(MemoryUnavailableError, match="OOM"):
        await store_on(handler).remember(note(), [KEY])


BAD_ANSWERS = [
    pytest.param(httpx.Response(200, text="<html>not json"), id="not-json"),
    pytest.param(httpx.Response(200, json={"result": "OK"}), id="not-a-list"),
    pytest.param(httpx.Response(200, json={"result": ["{broken"]}), id="broken-note"),
    pytest.param(
        httpx.Response(200, json={"result": ['[{"conversation_id": 1}]']}), id="bad-shape"
    ),
]


@pytest.mark.parametrize("answer", BAD_ANSWERS)
async def test_an_answer_that_is_not_notes_is_bad_data(answer):
    with pytest.raises(MemoryBadDataError):
        await store_on(failing_with(answer)).recall([KEY])


async def test_unreadable_notes_are_replaced_on_remember_and_reported():
    redis = FakeRedis()
    redis.values[KEY] = "{broken"

    with pytest.raises(MemoryBadDataError, match="replaced"):
        await store_on(redis).remember(note(), [KEY])

    assert await store_on(redis).recall([KEY]) == [note()]


async def test_the_token_never_appears_in_an_error_message():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": f"bad token {TOKEN}"})

    with pytest.raises(MemoryUnavailableError) as error:
        await store_on(handler).recall([KEY])

    assert TOKEN not in str(error.value)


async def test_a_pipeline_answer_that_is_not_a_list_of_replies_is_bad_data():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pipeline":
            return httpx.Response(200, json={"result": "OK"})
        return httpx.Response(200, json={"result": [None]})

    with pytest.raises(MemoryBadDataError):
        await store_on(handler).remember(note(), [KEY])
