"""Observability of the web path (TASK-033): a request id on every API response, one structured
summary line per API request (route, status, duration, conversation, model, fallback, error kind),
JSON log lines on request, and no customer text in any of it at INFO."""

import json
import logging
import re

import pytest

from intake_agent.llm import RateLimitedError
from intake_agent.llm.port import Fallback, ModelResponse
from intake_agent.web.observe import (
    REQUEST_LOGGER,
    JsonLogFormatter,
    configure_logging,
    fallback_model,
)
from tests.unit.test_web_api import DESCRIPTION, HAPPY_PATH, Runners, client_for, shared_limiter

HEX_ID = re.compile(r"[0-9a-f]{32}")
FALLBACK = Fallback(model_id="groq:openai/gpt-oss-20b", reason="groq:qwen rate limited: per minute")


def summaries(caplog):
    return [r for r in caplog.records if r.name == REQUEST_LOGGER]


def test_every_api_response_carries_its_own_request_id():
    client = client_for()

    first = client.post("/api/start")
    second = client.get("/api/health")

    ids = [first.headers["x-request-id"], second.headers["x-request-id"]]
    assert all(HEX_ID.fullmatch(i) for i in ids) and ids[0] != ids[1]


def test_one_summary_line_per_request_with_route_status_duration_and_conversation(caplog):
    caplog.set_level(logging.INFO)
    client = client_for()

    started = client.post("/api/start")
    token = started.json()["token"]
    client.post("/api/turn", json={"token": token, "text": "NG-123456"})

    lines = summaries(caplog)
    assert [line.fields["route"] for line in lines] == ["/api/start", "/api/turn"]
    start = lines[0].fields
    assert start["request_id"] == started.headers["x-request-id"]
    assert (start["method"], start["status"]) == ("POST", 200)
    assert isinstance(start["duration_ms"], int) and start["duration_ms"] >= 0
    assert start["conversation_id"] == started.json()["view"]["conversation_id"]
    assert start["model"] == "fake-scripted" and start["fallback_used"] is False
    assert start["error"] is None and start["error_kinds"] == []


def test_the_summary_names_the_fallback_model_when_it_answered(caplog):
    caplog.set_level(logging.INFO)
    client = client_for(Runners([], [ModelResponse(text="Thanks!", fallback=FALLBACK)]))
    token = client.post("/api/start").json()["token"]

    client.post("/api/turn", json={"token": token, "text": "hello"})

    turn = summaries(caplog)[-1].fields
    assert turn["fallback_used"] is True
    assert turn["model"] == "groq:openai/gpt-oss-20b"
    assert turn["error_kinds"] == ["llm/model_fallback"]


def test_the_summary_carries_the_error_kinds_and_refusals(caplog):
    caplog.set_level(logging.INFO)
    busy = RateLimitedError("HTTP 429: rate limit reached", retry_after_s=30)
    client = client_for(Runners([], [busy, busy]), limiter=shared_limiter(per_minute=2))
    token = client.post("/api/start").json()["token"]

    client.post("/api/turn", json={"token": token, "text": "NG-123456"})
    client.post("/api/turn", json={"token": token, "text": "NG-123456"})  # over the limit

    turn, refused = (line.fields for line in summaries(caplog)[-2:])
    assert turn["error_kinds"] == ["llm/rate_limited"] and turn["error"] is None
    assert (refused["status"], refused["error"]) == (429, "too_many_requests")


def test_a_bug_still_gets_a_summary_line_and_a_request_id(caplog):
    from tests.unit.test_web_api import BrokenRunners

    caplog.set_level(logging.INFO)
    response = client_for(BrokenRunners()).post("/api/start")

    line = summaries(caplog)[-1].fields
    assert (line["status"], line["error"]) == (500, "internal")
    assert line["request_id"] == response.headers["x-request-id"]


def test_no_customer_text_reaches_the_info_logs_or_the_summaries(caplog):
    caplog.set_level(logging.INFO)
    client = client_for()
    token = client.post("/api/start").json()["token"]
    for text in ["NG-12", *HAPPY_PATH]:
        token = client.post("/api/turn", json={"token": token, "text": text}).json()["token"]

    formatter = JsonLogFormatter()
    logged = caplog.text + "".join(formatter.format(r) for r in caplog.records)
    for said in ["NG-12", "NG-123456", DESCRIPTION, "asap"]:
        assert said not in logged


def test_only_api_requests_are_summarised(caplog):
    caplog.set_level(logging.INFO)
    client = client_for()

    client.get("/not-an-api-path")

    assert summaries(caplog) == []


def test_json_lines_carry_level_logger_message_fields_and_the_request_id():
    record = logging.LogRecord(
        "intake_agent.web.requests", logging.INFO, __file__, 1, "POST %s", ("/api/turn",), None
    )
    record.fields = {"route": "/api/turn", "status": 200}

    line = json.loads(JsonLogFormatter().format(record))

    assert line["level"] == "INFO" and line["logger"] == "intake_agent.web.requests"
    assert line["message"] == "POST /api/turn"
    assert (line["route"], line["status"]) == ("/api/turn", 200)
    assert "time" in line


def test_a_json_line_names_an_exception_by_type_only():
    try:
        raise RuntimeError("bug while handling 'my order NG-999999'")
    except RuntimeError:
        import sys

        record = logging.LogRecord(
            "intake_agent.web", logging.ERROR, __file__, 1, "unexpected", (), sys.exc_info()
        )

    line = JsonLogFormatter().format(record)

    assert "RuntimeError" in line and "NG-999999" not in line


def test_request_summaries_are_logged_even_when_the_log_level_is_warning():
    requests = logging.getLogger(REQUEST_LOGGER)
    before = requests.level
    try:
        configure_logging("WARNING", "json")
        assert requests.isEnabledFor(logging.INFO)
    finally:
        requests.setLevel(before)


@pytest.mark.parametrize(
    ("message", "model"),
    [
        (FALLBACK.note, "groq:openai/gpt-oss-20b"),
        (f"summary {FALLBACK.note}", "groq:openai/gpt-oss-20b"),
        ("something else", None),
    ],
)
def test_the_fallback_model_is_read_from_the_fallback_note(message, model):
    assert fallback_model(message) == model
