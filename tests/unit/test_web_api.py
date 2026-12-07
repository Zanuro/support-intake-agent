"""Web API (PRD 002, TASK-015): one HTTP request = one customer turn, the conversation travels in a
signed token, every request builds a fresh SessionRunner. FastAPI's TestClient + Fakes only."""

import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from intake_agent import session_token
from intake_agent.agent import IntakeAgent
from intake_agent.agent.intake_agent import RATE_LIMITED_REPLY as RATE_LIMITED_LINE
from intake_agent.agent.summariser import Summariser
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.llm import FakeChatModel, RateLimitedError
from intake_agent.session import GREETING, SessionRunner
from intake_agent.speech import InvalidAudioError, Transcript, TranscriptionFailedError
from intake_agent.speech.fake import FakeSpeechToText
from intake_agent.storage import InMemoryConversationRepository
from intake_agent.web import Health, WebServices, create_app
from intake_agent.web.bot_check import BotCheckResult, NoBotCheck, Verdict
from intake_agent.web.errors import INTERNAL_LINE
from intake_agent.web.limits import SlidingWindowLimiter
from intake_agent.web.ratelimit import (
    InMemoryRateLimitStore,
    RateLimitStoreError,
    SharedRateLimiter,
)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
BOT_CHECK_LINE = "Sorry, we couldn't confirm you're a person. Please reload the page and try again."
SECRET = "test-web-secret-not-for-production"


class Runners:
    """Builds a fresh runner per request, as a serverless function does. `scripts` are the chat
    model responses of each request in order; once used up, the unscripted (offline) Fake."""

    def __init__(self, *scripts, clock=None, memory=None):
        self.scripts = list(scripts)
        self.clock = clock or FakeClock(NOW)
        self.built = 0
        self.memory = memory
        self.ids = SequentialIds()  # with memory: every conversation needs its own id

    @asynccontextmanager
    async def open(self):
        self.built += 1
        script = self.scripts.pop(0) if self.scripts else []
        yield SessionRunner(
            agent=IntakeAgent(FakeChatModel(script), retry_delay_s=0),
            repository=InMemoryConversationRepository(),
            clock=self.clock,
            ids=self.ids if self.memory is not None else SequentialIds(),
            ticket_ids=SequentialIds(prefix="TKT"),
            summariser=Summariser(FakeChatModel(), timeout_s=5),
            memory=self.memory,
        )


def shared_limiter(per_minute=1000, starts_per_day=1000, store=None, clock=None):
    clock = clock or FakeClock(NOW)
    return SharedRateLimiter(
        store or InMemoryRateLimitStore(),
        secret=SecretStr(SECRET),
        per_minute=per_minute,
        starts_per_day=starts_per_day,
        clock=clock,
        fallback=SlidingWindowLimiter(per_minute, timedelta(minutes=1), clock),
    )


OFFLINE = Health(ok=True, mode="offline", chat_model="fake-scripted", stt_model="fake-stt")


def client_for(
    runners=None,
    *,
    stt=None,
    clock=None,
    limiter=None,
    health=OFFLINE,
    problems=(),
    bot_check=None,
    stats=None,
):
    async def check_health():
        return health

    services = WebServices(
        open_runner=(runners or Runners()).open,
        recogniser=stt or FakeSpeechToText(),
        secret=SecretStr(SECRET),
        clock=clock or FakeClock(NOW),
        limiter=limiter or shared_limiter(),
        health=check_health,
        problems=problems,
        bot_check=bot_check or NoBotCheck(),
        stats=stats,
    )
    return TestClient(create_app(services), raise_server_exceptions=False)


def test_start_greets_and_hands_out_a_signed_token_and_the_empty_ticket():
    client = client_for()

    response = client.post("/api/start")

    assert response.status_code == 200
    body = response.json()
    assert body["replies"] == [GREETING]
    snapshot = session_token.decode(body["token"], SECRET, NOW)
    assert snapshot.record.turns[0].text == GREETING
    view = body["view"]
    assert (view["status"], view["phase"], view["close_reason"]) == (
        "in_progress",
        "collecting",
        None,
    )
    assert view["missing"] == ["order number", "description", "kind of problem", "urgency"]


DESCRIPTION = "The tent pole snapped the first time I set it up"
HAPPY_PATH = ["NG-123456", DESCRIPTION, "broken", "asap", "yes"]


def converse(client, said):
    """Start, then one turn per message; the responses of every request."""
    responses = [client.post("/api/start")]
    for text in said:
        token = responses[-1].json()["token"]
        responses.append(client.post("/api/turn", json={"token": token, "text": text}))
    return responses


def test_a_conversation_held_turn_by_turn_closes_complete_and_returns_the_record():
    runners = Runners()
    client = client_for(runners)

    responses = converse(client, HAPPY_PATH)

    assert all(r.status_code == 200 for r in responses)
    assert runners.built == len(HAPPY_PATH) + 1  # a fresh runner for every request
    middle = responses[2].json()
    assert middle["view"]["fields"][0]["value"] == "NG-123456" and middle["record"] is None
    last = responses[-1].json()
    view = last["view"]
    assert (view["status"], view["close_reason"]) == ("complete", "confirmed")
    assert view["ticket_id"] == "TKT-1" and view["missing"] == []
    by_name = {f["name"]: f["value"] for f in view["fields"]}
    assert by_name["category"] == "a damaged item" and by_name["urgency"] == "high urgency"
    record = last["record"]
    assert record["ticket"]["ticket_id"] == "TKT-1" and record["summary"] is not None
    assert "TKT-1" in last["replies"][-1]


def test_end_closes_the_conversation_abandoned_and_returns_the_final_record():
    client = client_for()
    opened = converse(client, HAPPY_PATH[:2])[-1].json()

    response = client.post("/api/end", json={"token": opened["token"]})

    assert response.status_code == 200
    body = response.json()
    assert (body["view"]["status"], body["view"]["close_reason"]) == ("abandoned", "input_ended")
    record = body["record"]
    assert record["ended_at"] is not None and record["summary"] is not None
    assert record["draft"]["order_number"] == "NG-123456"


EXPIRED = "This conversation expired, please start a new one."


def tampered(token):
    payload, signature = token.split(".")
    return f"{payload[:-2]}AA.{signature}"


def other_secret_token(token):
    snapshot = session_token.decode(token, SECRET, NOW)
    return session_token.encode(snapshot, "someone-elses-secret", NOW)


@pytest.mark.parametrize(
    "spoil",
    [lambda token: "garbage", tampered, other_secret_token],
    ids=["garbage", "tampered", "wrong_secret"],
)
@pytest.mark.parametrize("path", ["/api/turn", "/api/end"])
def test_a_bad_token_is_a_400_asking_to_start_again(spoil, path):
    runners = Runners()
    client = client_for(runners)
    token = client.post("/api/start").json()["token"]

    response = client.post(path, json={"token": spoil(token), "text": "NG-123456"})

    assert response.status_code == 400
    assert response.json() == {"error": "invalid_session", "line": EXPIRED}
    assert runners.built == 1  # nothing was run for the bad token


class MovableClock:
    def __init__(self, now):
        self.current = now

    def now(self):
        return self.current


def test_a_token_idle_for_over_an_hour_has_expired():
    clock = MovableClock(NOW)
    client = client_for(clock=clock)
    token = client.post("/api/start").json()["token"]
    clock.current = NOW + timedelta(hours=1, minutes=1)

    response = client.post("/api/turn", json={"token": token, "text": "NG-123456"})

    assert response.status_code == 400 and response.json()["line"] == EXPIRED


def test_a_message_over_1000_characters_is_a_413_and_runs_nothing():
    runners = Runners()
    client = client_for(runners)
    token = client.post("/api/start").json()["token"]

    response = client.post("/api/turn", json={"token": token, "text": "x" * 1001})

    assert response.status_code == 413
    body = response.json()
    assert body["error"] == "message_too_long" and "too long" in body["line"]
    assert runners.built == 1
    ok = client.post("/api/turn", json={"token": token, "text": "NG-123456" + " " * 991})
    assert ok.status_code == 200  # exactly 1000 is fine


@pytest.mark.parametrize("text", ["", "   \n "])
def test_an_empty_message_is_a_400_and_runs_nothing(text):
    runners = Runners()
    client = client_for(runners)
    token = client.post("/api/start").json()["token"]

    response = client.post("/api/turn", json={"token": token, "text": text})

    assert response.status_code == 400
    assert response.json()["error"] == "empty_message"
    assert runners.built == 1


def test_a_rate_limited_model_gets_the_apology_line_not_an_error_page():
    busy = RateLimitedError("HTTP 429: rate limit reached", retry_after_s=30)
    runners = Runners([], [busy, busy])  # start, then a turn whose call and retry are refused
    client = client_for(runners)
    token = client.post("/api/start").json()["token"]

    response = client.post("/api/turn", json={"token": token, "text": "NG-123456"})

    assert response.status_code == 200
    body = response.json()
    assert body["replies"] == [RATE_LIMITED_LINE]
    snapshot = session_token.decode(body["token"], SECRET, NOW)
    assert [e.kind for e in snapshot.record.errors] == ["rate_limited"]
    assert snapshot.record.turns[-2].text == "NG-123456"  # the turn is kept in the token


WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 2000  # what MediaRecorder hands over (not decoded here)


def upload(client, data=WEBM, content_type="audio/webm;codecs=opus", token=None):
    files = {"audio": ("turn.webm", data, content_type)}
    return client.post("/api/transcribe", files=files, data={"token": token} if token else {})


def test_a_recording_comes_back_as_text_the_page_sends_as_a_turn():
    stt = FakeSpeechToText(["My order number is NG-482913."])
    client = client_for(stt=stt)

    response = upload(client)

    assert response.status_code == 200
    body = response.json()
    assert (body["text"], body["language"], body["line"]) == (
        "My order number is NG-482913.",
        "en",
        None,
    )
    assert body["stt"] == {"confidence": 0.95, "language": "en", "audio_ms": 1000}
    heard = stt.recordings[0]
    assert (heard.data, heard.content_type, heard.filename) == (
        WEBM,
        "audio/webm;codecs=opus",
        "turn.webm",
    )


def test_a_recording_over_2_mb_is_a_413_and_is_not_transcribed():
    stt = FakeSpeechToText(["unused"])
    client = client_for(stt=stt)

    response = upload(client, data=b"\x00" * (2 * 1024 * 1024 + 1))

    assert response.status_code == 413
    assert response.json()["error"] == "audio_too_large" and "too long" in response.json()["line"]
    assert stt.recordings == []


def test_a_recording_over_30_seconds_is_a_413_and_its_words_are_not_used():
    """The server never decodes webm/mp4, so the length is the one the recogniser measured."""
    long_one = Transcript(
        text="a very long story",
        language="en",
        duration_s=31.0,
        confidence=0.9,
        low_confidence=False,
    )
    client = client_for(stt=FakeSpeechToText([long_one]))

    response = upload(client)

    assert response.status_code == 413
    assert response.json()["error"] == "audio_too_long"


DIDNT_CATCH_START = "Sorry, I didn't catch that"


@pytest.mark.parametrize(
    ("heard", "kind"),
    [
        (TranscriptionFailedError("HTTP 503: over capacity"), "transcription_failed"),
        (InvalidAudioError("HTTP 400: could not process file"), "invalid_audio"),
        (Transcript.empty(1.0), "empty_transcript"),
    ],
    ids=["failed", "invalid", "empty"],
)
def test_nothing_usable_heard_asks_again_and_notes_it_in_the_conversation(heard, kind):
    client = client_for(stt=FakeSpeechToText([heard]))
    token = client.post("/api/start").json()["token"]

    response = upload(client, token=token)

    assert response.status_code == 200
    body = response.json()
    assert body["text"] == "" and body["line"].startswith(DIDNT_CATCH_START)
    errors = session_token.decode(body["token"], SECRET, NOW).record.errors
    assert [(e.stage, e.kind) for e in errors] == [("stt", kind)]


def test_unsure_words_come_back_for_the_customer_to_check_instead_of_being_sent():
    unsure = Transcript(
        text="my order is and gee four",
        language="en",
        duration_s=2.0,
        confidence=0.2,
        low_confidence=True,
    )
    client = client_for(stt=FakeSpeechToText([unsure]))
    token = client.post("/api/start").json()["token"]

    body = upload(client, token=token).json()

    assert body["text"] == "my order is and gee four"
    assert body["line"] is not None and "check" in body["line"]
    errors = session_token.decode(body["token"], SECRET, NOW).record.errors
    assert [e.kind for e in errors] == ["low_confidence"]


def test_a_spoken_turn_keeps_how_it_was_heard_in_the_record():
    client = client_for()
    token = client.post("/api/start").json()["token"]
    heard = {"confidence": 0.9, "language": "es", "audio_ms": 2300}

    said = "Mi pedido es NG-123456"  # an order number alone keeps the language (TASK-018)
    body = client.post("/api/turn", json={"token": token, "text": said, "stt": heard}).json()

    record = session_token.decode(body["token"], SECRET, NOW).record
    customer = record.turns[1]
    assert customer.text == said and customer.stt is not None
    assert customer.stt.model_dump() == heard
    assert record.language == "es"


@pytest.mark.parametrize("path", ["/api/turn", "/api/end"])
def test_a_closed_conversation_takes_no_more_turns(path):
    client = client_for()
    closed = converse(client, HAPPY_PATH)[-1].json()["token"]

    response = client.post(path, json={"token": closed, "text": "one more thing"})

    assert response.status_code == 409
    assert response.json()["error"] == "conversation_closed"
    assert "new" in response.json()["line"]


@pytest.mark.parametrize(
    "body",
    [{"text": "my secret order NG-999999"}, {"token": 5, "text": "my secret order NG-999999"}],
    ids=["no_token", "token_not_text"],
)
def test_a_malformed_request_is_a_400_that_does_not_echo_what_was_sent(body):
    client = client_for()

    response = client.post("/api/turn", json=body)

    assert response.status_code == 400
    assert response.json()["error"] == "bad_request"
    assert "NG-999999" not in response.text


class BrokenRunners(Runners):
    """A bug somewhere below the API: the runner can't even be built."""

    @asynccontextmanager
    async def open(self):
        said = "my secret order NG-999999"
        raise RuntimeError(f"bug while handling {said!r}")
        yield


def test_an_unexpected_error_is_a_generic_500_logged_without_customer_text(caplog):
    caplog.set_level(logging.INFO)
    client = client_for(BrokenRunners())

    response = client.post("/api/start")

    assert response.status_code == 500
    assert response.json() == {"error": "internal", "line": INTERNAL_LINE}
    assert "RuntimeError" in caplog.text  # what failed and where, for the developer
    assert "NG-999999" not in caplog.text and "NG-999999" not in response.text


def test_a_client_over_the_per_ip_soft_limit_gets_a_429_with_a_line():
    limiter = shared_limiter(per_minute=2, clock=MovableClock(NOW))
    runners = Runners()
    client = client_for(runners, limiter=limiter)
    me = {"x-forwarded-for": "203.0.113.7, 10.0.0.1"}  # the client, then Vercel's proxy

    first = client.post("/api/start", headers=me)
    client.post("/api/turn", headers=me, json={"token": first.json()["token"], "text": "hi"})
    refused = client.post("/api/start", headers=me)
    someone_else = client.post("/api/start", headers={"x-forwarded-for": "198.51.100.2"})

    assert refused.status_code == 429
    assert refused.json()["error"] == "too_many_requests" and refused.json()["line"]
    assert refused.headers["retry-after"] == "60"
    assert runners.built == 3  # the refused request ran nothing
    assert someone_else.status_code == 200
    assert client.get("/api/health").status_code != 429  # only conversation requests count


def test_a_client_over_its_daily_conversation_starts_gets_a_429_until_the_day_ends():
    limiter = shared_limiter(starts_per_day=2, clock=MovableClock(NOW))
    runners = Runners()
    client = client_for(runners, limiter=limiter)
    me = {"x-forwarded-for": "203.0.113.7"}

    first = client.post("/api/start", headers=me)
    client.post("/api/start", headers=me)
    turn = client.post("/api/turn", headers=me, json={"token": first.json()["token"], "text": "hi"})
    refused = client.post("/api/start", headers=me)

    assert turn.status_code == 200  # turns of an open conversation go on
    assert refused.status_code == 429
    assert refused.json()["error"] == "daily_start_limit"
    assert "00:00 UTC" in refused.json()["line"]
    assert refused.headers["retry-after"] == str(12 * 3600)  # NOW is 12:00 UTC
    assert runners.built == 3


class DownStore:
    async def increment(self, counters, now):
        raise RateLimitStoreError("rate limit database failed: OperationalError")


def test_a_rate_limit_store_that_is_down_lets_the_conversation_go_on(caplog):
    caplog.set_level(logging.WARNING)
    client = client_for(limiter=shared_limiter(store=DownStore()))

    response = client.post("/api/start", headers={"x-forwarded-for": "203.0.113.7"})

    assert response.status_code == 200
    assert "rate limit store unavailable" in caplog.text
    assert "203.0.113.7" not in caplog.text


def test_health_reports_the_models_and_fails_with_a_503_when_not_ready():
    ready = Health(
        ok=True, mode="hosted", chat_model="qwen/qwen3.8-27b", stt_model="whisper-large-v3-turbo"
    )
    broken = ready.model_copy(
        update={"ok": False, "problems": ["the model endpoint rejected the API key"]}
    )

    up = client_for(health=ready).get("/api/health")
    down = client_for(health=broken).get("/api/health")

    assert up.status_code == 200 and up.json()["chat_model"] == "qwen/qwen3.8-27b"
    assert down.status_code == 503 and down.json()["problems"] == broken.problems


def test_responses_never_carry_the_secret_and_info_logs_never_carry_customer_text(caplog):
    caplog.set_level(logging.INFO)
    stt = FakeSpeechToText([Transcript.empty(1.0)])
    client = client_for(stt=stt)

    responses = converse(client, ["NG-12", *HAPPY_PATH])
    responses.append(upload(client, token=responses[1].json()["token"]))
    responses.append(client.post("/api/turn", json={"token": "x", "text": DESCRIPTION}))

    for response in responses:
        assert SECRET not in response.text
    for said in ["NG-12", "NG-123456", DESCRIPTION]:
        assert said not in caplog.text


@pytest.mark.parametrize("path", ["/api/start", "/api/turn", "/api/end", "/api/transcribe"])
def test_a_misconfigured_demo_says_it_is_unavailable_instead_of_failing(path):
    runners = Runners()
    client = client_for(runners, problems=("INTAKE_SESSION_SECRET is not set",))

    response = client.post(path, json={"token": "t", "text": "hi"})

    assert response.status_code == 503
    body = response.json()
    assert body["error"] == "unavailable" and "temporarily unavailable" in body["line"]
    assert "INTAKE_SESSION_SECRET" not in response.text  # the fix is for the owner, not the page
    assert runners.built == 0


def test_the_view_carries_the_conversation_language_so_the_page_speaks_it():
    client = client_for()
    token = client.post("/api/start").json()["token"]
    said = "Hola, mi pedido es NG-123456 y la tienda llegó rota"

    body = client.post("/api/turn", json={"token": token, "text": said}).json()

    assert body["view"]["language"] == "es"


class ScriptedBotCheck:
    """A bot check that answers with a given verdict and keeps the tokens it was shown."""

    def __init__(self, verdict, reason=""):
        self.result = BotCheckResult(verdict, reason)
        self.tokens: list[str | None] = []

    @property
    def site_key(self):
        return "test-site-key"

    async def verify(self, token):
        self.tokens.append(token)
        return self.result


def bot_checked_client(bot_check, runners=None):
    return client_for(runners, bot_check=bot_check)


def test_a_start_whose_bot_check_is_rejected_gets_a_403_line_and_runs_nothing():
    runners = Runners()
    bot_check = ScriptedBotCheck(Verdict.REJECTED, "invalid-input-response")
    client = bot_checked_client(bot_check, runners)

    response = client.post("/api/start", json={"turnstile_token": "a-forged-token"})

    assert response.status_code == 403
    assert response.json() == {"error": "bot_check_failed", "line": BOT_CHECK_LINE}
    assert bot_check.tokens == ["a-forged-token"]
    assert runners.built == 0


def test_a_start_whose_bot_check_passes_starts_and_turns_need_no_token():
    bot_check = ScriptedBotCheck(Verdict.PASSED)
    client = bot_checked_client(bot_check)

    started = client.post("/api/start", json={"turnstile_token": "good-token"})
    turn = client.post("/api/turn", json={"token": started.json()["token"], "text": "NG-123456"})

    assert started.status_code == 200 and turn.status_code == 200
    assert bot_check.tokens == ["good-token"]  # checked once, on the start


def test_a_bot_check_that_is_down_lets_the_conversation_start_with_a_warning(caplog):
    caplog.set_level(logging.WARNING)
    client = bot_checked_client(ScriptedBotCheck(Verdict.UNAVAILABLE, "ConnectError"))

    response = client.post("/api/start", json={"turnstile_token": "good-token"})

    assert response.status_code == 200
    assert "bot check unavailable (ConnectError)" in caplog.text
    assert "good-token" not in caplog.text


def test_a_start_without_a_body_is_still_a_start():
    """The bot check is off by default: the page (and older pages) may send no token."""
    assert client_for().post("/api/start").status_code == 200


def test_start_from_customer_held_fields_revalidates_requires_fresh_confirmation():
    client = client_for()
    prior = {
        "order_number": "NG-123456",
        "description": DESCRIPTION,
        "category": "wrong_item",
        "urgency": "high",
        "customer_name": "Dana",
    }
    restored = client.post("/api/start", json={"resume_fields": prior, "language": "es"}).json()
    assert restored["view"]["phase"] == "confirming"
    assert restored["record"] is None
    assert DESCRIPTION in restored["replies"][0]
    assert restored["view"]["language"] == "es"
    done = client.post("/api/turn", json={"token": restored["token"], "text": "sí"}).json()
    assert done["record"]["ticket"]["customer_name"] == "Dana"
    invalid = client.post("/api/start", json={"resume_fields": {**prior, "order_number": "123"}})
    assert invalid.status_code == 400


def test_daily_limit_wins_when_both_limits_expire_in_the_same_minute():
    late = MovableClock(NOW.replace(hour=23, minute=59, second=52))
    client = client_for(limiter=shared_limiter(per_minute=1, starts_per_day=1, clock=late))
    assert client.post("/api/start").status_code == 200
    refused = client.post("/api/start")
    assert refused.headers["retry-after"] == "8"
    assert refused.json()["error"] == "daily_start_limit"
