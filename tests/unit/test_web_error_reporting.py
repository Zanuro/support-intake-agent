"""Optional Sentry error reporting (TASK-033): on only with SENTRY_DSN, PII collection off, and a
`before_send` that scrubs message text, emails, order numbers and tokens from every event. The
end-to-end test captures what the SDK would send with an in-process transport: no network."""

import json
from typing import ClassVar

import pytest
import sentry_sdk
from pydantic import SecretStr
from sentry_sdk.transport import Transport

from intake_agent.web.error_reporting import (
    init_error_reporting,
    scrub_breadcrumb,
    scrub_event,
    scrub_text,
)
from tests.unit.test_web_api import SECRET, BrokenRunners, client_for

SESSION_TOKEN = "eJyrVkrNzcxTslJQKkktLlGqBQBGvAa_xyz123.Zm9vYmFyYmF6cXV4cXV1eDEyMzQ1Njc4OQ"


@pytest.mark.parametrize(
    ("text", "gone", "kept"),
    [
        ("customer hiker@example.com wrote", "hiker@example.com", "customer"),
        ("order NG-123456 failed", "NG-123456", "order"),
        ("order ng 123 456 failed", "123 456", "order"),
        (f"token {SESSION_TOKEN}", SESSION_TOKEN, "token"),
        ("Authorization: Bearer gsk_live_abcdef123456", "gsk_live_abcdef123456", "Authorization"),
        ("key gsk_abcdefgh12345678", "gsk_abcdefgh12345678", "key"),
        ("postgresql://u:pw@host/db?sslmode=require", "pw@host", ""),
        ("secret " + "ab12" * 16, "ab12" * 16, "secret"),
    ],
    ids=["email", "order", "loose_order", "session_token", "bearer", "api_key", "db_url", "hex"],
)
def test_scrub_text_removes_personal_data_and_secrets(text, gone, kept):
    scrubbed = scrub_text(text)

    assert gone not in scrubbed and kept in scrubbed


def test_scrub_text_keeps_request_and_conversation_ids():
    """32-hex ids are what correlates an event with the logs; secrets are 64 hex."""
    request_id = "0123456789abcdef0123456789abcdef"

    assert scrub_text(f"request {request_id}") == f"request {request_id}"


def an_event():
    return {
        "message": "turn failed for hiker@example.com",
        "logentry": {"message": "unexpected %s", "params": ["NG-123456"]},
        "user": {"ip_address": "203.0.113.7", "email": "hiker@example.com"},
        "request": {
            "method": "POST",
            "url": "https://nimbus-intake-demo.vercel.app/api/turn",
            "query_string": "token=abc",
            "data": {"token": SESSION_TOKEN, "text": "my tent pole snapped, NG-123456"},
            "cookies": {"session": "x"},
            "headers": {
                "User-Agent": "Mozilla/5.0",
                "X-Forwarded-For": "203.0.113.7",
                "Authorization": "Bearer x",
            },
        },
        "exception": {
            "values": [
                {
                    "type": "RuntimeError",
                    "value": "bug while handling 'my tent pole snapped, NG-123456'",
                    "stacktrace": {
                        "frames": [
                            {
                                "function": "turn",
                                "filename": "intake_agent/web/app.py",
                                "vars": {"text": "my tent pole snapped"},
                            }
                        ]
                    },
                }
            ]
        },
        "breadcrumbs": {
            "values": [{"category": "intake_agent", "message": "conversation abc: hiker@x.io"}]
        },
        "extra": {"said": "call me at hiker@example.com"},
    }


def test_scrub_event_drops_bodies_users_values_and_frame_variables():
    event = scrub_event(an_event(), {})

    assert event is not None
    sent = json.dumps(event)
    for gone in [
        "hiker@",
        "NG-123456",
        "tent pole",
        SESSION_TOKEN,
        "203.0.113.7",
        "token=abc",
        "Bearer",
    ]:
        assert gone not in sent, gone
    error = event["exception"]["values"][0]
    assert error["type"] == "RuntimeError"  # what failed and where stays
    assert error["stacktrace"]["frames"][0]["function"] == "turn"
    request = event["request"]
    assert request["method"] == "POST"
    assert request["url"] == "https://nimbus-intake-demo.vercel.app/api/turn"
    assert event["request"]["headers"] == {"User-Agent": "Mozilla/5.0"}


def test_scrub_breadcrumb_scrubs_its_message_and_data():
    crumb = {"message": "recall for NG-123456", "data": {"email": "hiker@example.com"}}

    scrubbed = scrub_breadcrumb(crumb, {})

    assert scrubbed is not None and "NG-123456" not in json.dumps(scrubbed)
    assert "hiker@example.com" not in json.dumps(scrubbed)


class CapturingTransport(Transport):
    """What the SDK would send, kept in process."""

    sent: ClassVar[list[str]] = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            CapturingTransport.sent.append(item.payload.get_bytes().decode("utf-8", "replace"))


@pytest.fixture
def sentry():
    CapturingTransport.sent = []
    yield CapturingTransport.sent
    sentry_sdk.get_client().close()
    sentry_sdk.init()  # no DSN: reporting off again for the other tests


def test_a_bug_on_the_web_path_reaches_sentry_scrubbed(sentry):
    init_error_reporting(
        SecretStr("https://public@sentry.invalid/1"), "test", transport=CapturingTransport
    )
    client = client_for(BrokenRunners())

    response = client.post("/api/start", headers={"x-forwarded-for": "203.0.113.7"})
    sentry_sdk.flush()

    assert response.status_code == 500
    sent = "".join(sentry)
    assert "RuntimeError" in sent
    assert "NG-999999" not in sent and "203.0.113.7" not in sent and SECRET not in sent


def test_without_a_dsn_nothing_is_reported(sentry):
    init_error_reporting(None, "test", transport=CapturingTransport)

    client_for(BrokenRunners()).post("/api/start")
    sentry_sdk.flush()

    assert sentry == []
