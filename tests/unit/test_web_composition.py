"""The web app built from settings (the composition root for Vercel and `make web`)."""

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
