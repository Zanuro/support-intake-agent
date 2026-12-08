"""The web app built from settings (the composition root for Vercel and `make web`)."""

import json
import subprocess
import sys

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from intake_agent.config import Settings

SECRET = "composition-test-secret-not-real"
KEY = "gsk_composition_test_key_789"


def offline_settings(**overrides):
    return Settings(_env_file=None, use_fakes=True, **overrides)


def test_offline_mode_holds_a_whole_conversation_with_fresh_fakes_per_request():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings()))
    token = client.post("/api/start").json()["token"]
    for text in ["NG-123456", "The tent pole snapped on the first night", "broken", "asap"]:
        token = client.post("/api/turn", json={"token": token, "text": text}).json()["token"]

    last = client.post("/api/turn", json={"token": token, "text": "yes"}).json()

    assert last["view"]["status"] == "complete" and last["record"]["ticket"] is not None
    health = client.get("/api/health").json()
    assert (health["ok"], health["mode"]) == (True, "offline")


def hosted_settings(**overrides):
    settings = Settings(
        _env_file=None,
        use_fakes=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.test/openai/v1",
        llm_model="qwen/qwen3.8-27b",
        summary_model="qwen/qwen3.8-27b",
        llm_api_key=SecretStr(KEY),
        session_secret=SecretStr(SECRET),
        llm_retry_delay_s=0,
    )
    return settings.model_copy(update=overrides)


class Endpoint:
    """The hosted endpoint as an in-process transport: lists the models, answers chat calls."""

    def __init__(self, models=("qwen/qwen3.8-27b", "whisper-large-v3-turbo"), status=200):
        self.models = models
        self.status = status
        self.paths: list[str] = []

    def handle(self, request):
        self.paths.append(request.url.path)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": f"bad key {KEY}"}})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "Thanks!"}}]}
        )


def hosted_client(endpoint, **overrides):
    from intake_agent.web.composition import app_from_settings

    app = app_from_settings(hosted_settings(**overrides), httpx.MockTransport(endpoint.handle))
    return TestClient(app)


def test_hosted_health_names_the_models_and_never_the_key_or_secret():
    endpoint = Endpoint()

    response = hosted_client(endpoint).get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert (body["mode"], body["chat_model"]) == ("hosted", "qwen/qwen3.8-27b")
    assert body["stt_model"] == "openai_compatible:whisper-large-v3-turbo"
    assert KEY not in response.text and SECRET not in response.text


def test_a_rejected_key_fails_health_without_showing_it():
    response = hosted_client(Endpoint(status=401)).get("/api/health")

    assert response.status_code == 503
    assert "INTAKE_LLM_API_KEY" in response.json()["problems"][0]
    assert KEY not in response.text


def test_hosted_without_a_session_secret_is_unavailable_and_says_why_in_health():
    endpoint = Endpoint()
    client = hosted_client(endpoint, session_secret=None)

    health = client.get("/api/health")
    start = client.post("/api/start")

    assert health.status_code == 503 and "INTAKE_SESSION_SECRET" in health.json()["problems"][0]
    assert start.status_code == 503 and start.json()["error"] == "unavailable"
    assert endpoint.paths == []  # nothing was sent to the model


def test_a_hosted_turn_runs_on_the_endpoint_without_a_readiness_call_per_request():
    endpoint = Endpoint()
    client = hosted_client(endpoint)
    token = client.post("/api/start").json()["token"]

    reply = client.post("/api/turn", json={"token": token, "text": "hello"}).json()

    assert reply["replies"] == ["Thanks!"]
    assert set(endpoint.paths) == {"/openai/v1/chat/completions"}  # no GET /models per turn


HEAVY_MODULES = ["faster_whisper", "kokoro_onnx", "sounddevice", "numpy", "ctranslate2"]


def test_the_web_app_never_imports_the_local_speech_stack():
    """PRD 002 contract 5: the deployed bundle installs without the `local` extra."""
    script = (
        "import sys\n"
        "from intake_agent.config import Settings\n"
        "from intake_agent.web.composition import app_from_settings\n"
        "app_from_settings(Settings(_env_file=None, use_fakes=False,"
        " llm_provider='openai_compatible', llm_api_key='k', session_secret='s'))\n"
        f"print(sorted(m for m in {HEAVY_MODULES!r} if m in sys.modules))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=60
    )

    assert result.stdout.strip() == "[]"


def test_an_invalid_setting_serves_an_unavailable_demo_naming_the_setting_not_its_value():
    from intake_agent.web.composition import app_from_environment

    def load():
        return Settings.model_validate({"web_requests_per_minute": "lots-of-them-please"})

    client = TestClient(app_from_environment(load))

    health = client.get("/api/health")
    start = client.post("/api/start")

    assert health.status_code == 503
    assert "web_requests_per_minute" in health.json()["problems"][0]
    assert "lots-of-them-please" not in health.text
    assert start.status_code == 503 and start.json()["error"] == "unavailable"


def test_an_invalid_environment_variable_serves_an_unavailable_demo_not_a_crash(monkeypatch):
    """Found by the browser tests (TASK-028): the stand-in offline settings of the unavailable
    demo read the same broken environment again, so the function crashed at import."""
    from intake_agent.web.composition import app_from_environment

    monkeypatch.setenv("INTAKE_WEB_REQUESTS_PER_MINUTE", "0")

    client = TestClient(app_from_environment(lambda: Settings(_env_file=None)))

    health = client.get("/api/health")
    assert health.status_code == 503
    assert "web_requests_per_minute" in health.json()["problems"][0]
    assert client.post("/api/start").json()["error"] == "unavailable"


def test_make_web_with_an_invalid_setting_serves_the_page_and_an_unavailable_demo():
    """`make web` (TASK-028): the same tolerance as Vercel's entry, not a crash at startup."""
    from intake_agent.web.composition import local_app

    def load():
        return Settings.model_validate({"web_requests_per_minute": "0"})

    client = TestClient(local_app(load))

    health = client.get("/api/health")

    assert health.status_code == 503
    assert "web_requests_per_minute" in health.json()["problems"][0]
    assert client.post("/api/start").status_code == 503
    assert client.get("/").status_code == 200  # the page, which shows the unavailable banner


class ToolRecordingEndpoint(Endpoint):
    """Also keeps the tool names each chat call offered the model."""

    def __init__(self):
        super().__init__()
        self.tools_offered: list[list[str]] = []

    def handle(self, request):
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            self.tools_offered.append([t["function"]["name"] for t in body.get("tools", [])])
        return super().handle(request)


def test_the_hosted_web_demo_offers_the_model_the_knowledge_base_search():
    """PRD 004 on the web path: the runner built per request gets the provided knowledge base."""
    endpoint = ToolRecordingEndpoint()
    client = hosted_client(endpoint)
    token = client.post("/api/start").json()["token"]

    client.post("/api/turn", json={"token": token, "text": "How long do refunds take?"})

    assert "search_knowledge_base" in endpoint.tools_offered[0]


def test_offline_a_question_is_answered_from_the_articles_and_the_view_names_the_source():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings()))
    token = client.post("/api/start").json()["token"]

    step = client.post("/api/turn", json={"token": token, "text": "How long do refunds take?"})

    body = step.json()
    assert body["replies"][0].startswith('From our "Refund policy" article:')
    assert body["view"]["sources"][0] == "Refund policy"
    after = client.post("/api/turn", json={"token": body["token"], "text": "NG-123456"}).json()
    assert after["view"]["sources"] == []  # only under the reply of the turn that searched


def test_a_broken_knowledge_base_makes_the_demo_unavailable_naming_the_setting(tmp_path):
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings(knowledge_dir=tmp_path / "nowhere")))

    health = client.get("/api/health")
    start = client.post("/api/start")

    assert health.status_code == 503 and "INTAKE_KNOWLEDGE_DIR" in health.json()["problems"][0]
    assert start.status_code == 503


class CappedPrimaryEndpoint(Endpoint):
    """The primary model is over its daily cap (429 TPD); the fallback answers."""

    def __init__(self):
        super().__init__(
            models=("qwen/qwen3.8-27b", "openai/gpt-oss-20b", "whisper-large-v3-turbo")
        )
        self.chat_models: list[str] = []

    def handle(self, request):
        if request.url.path.endswith("/chat/completions"):
            model = json.loads(request.content)["model"]
            self.chat_models.append(model)
            if model == "qwen/qwen3.8-27b":
                cap = {"error": {"message": "Rate limit reached on tokens per day (TPD)"}}
                return httpx.Response(429, json=cap, headers={"retry-after": "690"})
        return super().handle(request)


def test_health_names_the_fallback_model_too():
    client = hosted_client(CappedPrimaryEndpoint(), llm_fallback_model="openai/gpt-oss-20b")

    body = client.get("/api/health").json()

    assert body["ok"] is True
    assert (body["chat_model"], body["chat_fallback_model"]) == (
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
    )


def test_a_capped_primary_is_skipped_by_later_requests_of_the_same_instance():
    """Each request opens fresh models, but the daily caps are the process's: once the primary's
    cap is seen, the next turn goes straight to the fallback."""
    endpoint = CappedPrimaryEndpoint()
    client = hosted_client(endpoint, llm_fallback_model="openai/gpt-oss-20b")
    token = client.post("/api/start").json()["token"]

    first = client.post("/api/turn", json={"token": token, "text": "hello"}).json()
    asked = len(endpoint.chat_models)
    second = client.post("/api/turn", json={"token": first["token"], "text": "hello"}).json()

    assert first["replies"] == ["Thanks!"] and second["replies"] == ["Thanks!"]
    assert endpoint.chat_models[:2] == ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
    assert set(endpoint.chat_models[asked:]) == {"openai/gpt-oss-20b"}  # the primary is skipped


def test_memory_is_off_on_the_web_unless_switched_on_and_health_says_so():
    from intake_agent.web.composition import app_from_settings

    health = TestClient(app_from_settings(offline_settings())).get("/api/health").json()

    assert health["memory"] == "off"


class FakeUpstash:
    """Upstash's REST API in process: MGET on `/`, SET … EX pipelines on `/pipeline`."""

    def __init__(self):
        self.values: dict[str, str] = {}

    def handle(self, request):
        body = json.loads(request.content)
        if request.url.path == "/pipeline":
            for command in body:
                self.values[command[1]] = command[2]
            return httpx.Response(200, json=[{"result": "OK"}] * len(body))
        return httpx.Response(200, json={"result": [self.values.get(k) for k in body[1:]]})


def test_with_upstash_memory_a_second_web_conversation_hears_about_the_first():
    from intake_agent.web.composition import app_from_settings

    upstash = FakeUpstash()
    settings = offline_settings(
        memory="upstash",
        memory_rest_url="https://memory.upstash.test",
        memory_rest_token="upstash-test-token",
        session_secret=SecretStr(SECRET),
    )
    client = TestClient(app_from_settings(settings, httpx.MockTransport(upstash.handle)))
    token = client.post("/api/start").json()["token"]
    for text in ["NG-123456", "The tent pole snapped on the first night", "broken", "asap"]:
        token = client.post("/api/turn", json={"token": token, "text": text}).json()["token"]
    first = client.post("/api/turn", json={"token": token, "text": "yes"}).json()["record"]

    token = client.post("/api/start").json()["token"]
    second = client.post("/api/turn", json={"token": token, "text": "NG-123456"}).json()

    assert first["ticket"]["ticket_id"] in second["replies"][0]
    assert client.get("/api/health").json()["memory"] == "upstash"
    assert upstash.values and not any("123456" in key for key in upstash.values)
    assert not any("123456" in value for value in upstash.values.values())


def test_upstash_memory_without_its_url_makes_the_demo_unavailable_naming_the_setting():
    from intake_agent.web.composition import app_from_settings

    settings = offline_settings(memory="upstash", memory_rest_token="upstash-test-token")
    client = TestClient(app_from_settings(settings))

    health = client.get("/api/health")

    assert health.status_code == 503
    assert any("UPSTASH_REDIS_REST_URL" in p for p in health.json()["problems"])
    assert "upstash-test-token" not in health.text
    assert client.post("/api/start").status_code == 503


def test_the_page_says_what_memory_keeps_only_when_health_says_it_is_on():
    from pathlib import Path

    page = Path("public/index.html").read_text(encoding="utf-8")
    script = Path("public/app.js").read_text(encoding="utf-8")

    assert '<span id="memory-note" hidden>' in page and "kept for 30 days" in page
    assert 'ui.memoryNote.hidden = !health.memory || health.memory === "off"' in script


def test_postgres_memory_without_its_database_url_makes_the_demo_unavailable_naming_it():
    from intake_agent.web.composition import app_from_settings

    settings = offline_settings(memory="postgres", session_secret=SecretStr(SECRET))
    client = TestClient(app_from_settings(settings))

    health = client.get("/api/health")

    assert health.status_code == 503
    assert any("DATABASE_URL" in p for p in health.json()["problems"])


def test_the_rate_limit_is_kept_in_this_instance_unless_switched_to_postgres():
    from intake_agent.web.composition import app_from_settings

    health = TestClient(app_from_settings(offline_settings())).get("/api/health").json()

    assert health["rate_limit"] == "memory"


def test_the_daily_cap_on_conversation_starts_comes_from_the_settings():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings(web_starts_per_day=1)))

    assert client.post("/api/start").status_code == 200
    refused = client.post("/api/start")
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0


def test_a_postgres_rate_limit_without_a_database_url_makes_the_demo_unavailable_naming_it():
    from intake_agent.web.composition import app_from_settings

    settings = offline_settings(rate_limit_store="postgres", session_secret=SecretStr(SECRET))
    client = TestClient(app_from_settings(settings))

    health = client.get("/api/health")

    assert health.status_code == 503
    assert any(
        "INTAKE_RATE_LIMIT_STORE" in p and "DATABASE_URL" in p for p in health.json()["problems"]
    )


def test_a_postgres_rate_limit_that_cannot_connect_fails_open(caplog):
    """The database is down: the request goes on, checked by this instance's limiter."""
    from intake_agent.web.composition import app_from_settings

    settings = offline_settings(
        rate_limit_store="postgres",
        memory_database_url=SecretStr("postgresql://intake:pw-not-shown@127.0.0.1:1/x"),
        rate_limit_timeout_s=1.0,
        session_secret=SecretStr(SECRET),
    )
    client = TestClient(app_from_settings(settings))

    response = client.post("/api/start")

    assert response.status_code == 200
    assert client.get("/api/health").json()["rate_limit"] == "postgres"
    assert "rate limit store unavailable" in caplog.text and "pw-not-shown" not in caplog.text


class TurnstileAndModel(Endpoint):
    """The hosted endpoint plus Cloudflare's siteverify: only `good-token` passes."""

    def __init__(self):
        super().__init__()
        self.verified: list[str] = []

    def handle(self, request):
        if request.url.host == "challenges.cloudflare.com":
            token = request.content.decode().split("response=")[1].split("&")[0]
            self.verified.append(token)
            return httpx.Response(200, json={"success": token == "good-token", "error-codes": []})
        return super().handle(request)


def test_with_turnstile_keys_health_hands_out_the_site_key_and_starts_need_a_token():
    endpoint = TurnstileAndModel()
    client = hosted_client(
        endpoint,
        turnstile_site_key="0x4AAAAAAA-site-key",
        turnstile_secret=SecretStr("0x4AAAAAAA-secret-not-shown"),
    )

    health = client.get("/api/health")
    refused = client.post("/api/start", json={})
    started = client.post("/api/start", json={"turnstile_token": "good-token"})

    assert health.json()["turnstile_site_key"] == "0x4AAAAAAA-site-key"
    assert "secret-not-shown" not in health.text
    assert refused.status_code == 403 and refused.json()["error"] == "bot_check_failed"
    assert started.status_code == 200
    assert endpoint.verified == ["good-token"]  # no token: refused without asking Cloudflare


def test_turnstile_is_off_by_default():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings()))

    assert client.get("/api/health").json()["turnstile_site_key"] is None
    assert client.post("/api/start").status_code == 200


def test_only_one_turnstile_key_makes_the_demo_unavailable_naming_both():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings(turnstile_site_key="0x4AAAA-site")))

    health = client.get("/api/health")

    assert health.status_code == 503
    problem = " ".join(health.json()["problems"])
    assert "INTAKE_TURNSTILE_SITE_KEY" in problem and "INTAKE_TURNSTILE_SECRET" in problem


def test_stats_are_off_by_default_and_health_says_so():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings()))

    assert client.get("/api/health").json()["stats"] == "off"
    assert client.get("/api/stats").json() == {"enabled": False, "days": []}


def test_postgres_stats_without_a_database_url_make_the_demo_unavailable_naming_it():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(app_from_settings(offline_settings(stats="postgres")))

    health = client.get("/api/health")

    assert health.status_code == 503
    assert any("INTAKE_STATS" in p and "DATABASE_URL" in p for p in health.json()["problems"])


def test_postgres_stats_that_cannot_connect_never_fail_a_conversation(caplog):
    from intake_agent.web.composition import app_from_settings

    settings = offline_settings(
        stats="postgres",
        memory_database_url=SecretStr("postgresql://intake:pw-not-shown@127.0.0.1:1/x"),
        rate_limit_timeout_s=1.0,
    )
    client = TestClient(app_from_settings(settings))

    start = client.post("/api/start")
    stats = client.get("/api/stats")

    assert start.status_code == 200
    assert "stats write failed" in caplog.text and "pw-not-shown" not in caplog.text
    assert stats.status_code == 503 and stats.json()["error"] == "stats_unavailable"
    assert client.get("/api/health").json()["stats"] == "postgres"


def test_sentry_reporting_starts_only_with_a_dsn_read_from_sentry_dsn(monkeypatch):
    from intake_agent.web.composition import app_from_environment

    started: list[tuple[str | None, str | None]] = []

    def report(dsn, environment):
        started.append((dsn.get_secret_value() if dsn else None, environment))
        return dsn is not None

    monkeypatch.setenv("SENTRY_DSN", "https://public@sentry.example/1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    app_from_environment(lambda: Settings(_env_file=None), report=report)
    monkeypatch.delenv("SENTRY_DSN")
    app_from_environment(lambda: Settings(_env_file=None), report=report)

    assert started == [("https://public@sentry.example/1", "production"), (None, "production")]


def test_event_archiving_requires_database_and_private_cleanup_credentials():
    from intake_agent.web.composition import app_from_settings

    client = TestClient(
        app_from_settings(
            Settings(event_archive="postgres", memory_database_url=None, archive_cron_secret=None)
        )
    )
    assert client.get("/api/health").status_code == 503
    assert client.post("/api/start").status_code == 503


def test_without_a_hosted_key_the_local_page_hears_the_microphone_with_local_whisper():
    """TASK-065: `make web` on Ollama had no recogniser, so a spoken turn came back empty."""
    from intake_agent.web.composition import services_from_settings

    settings = Settings(
        _env_file=None, use_fakes=False, stt_model="small", session_secret=SecretStr(SECRET)
    )

    services = services_from_settings(settings)

    assert services.recogniser.model_id == "faster-whisper:small"  # loads on first use only
