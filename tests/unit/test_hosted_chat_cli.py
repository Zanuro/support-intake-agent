"""`make chat` on the hosted (OpenAI-compatible) provider, against a loopback stand-in for the
endpoint: the factory's provider switch, the startup check and the recorded model id. Nothing
leaves the machine."""

import http.server
import json
import os
import socket
import subprocess
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from typing import ClassVar

KEY = "gsk_cli_test_secret_456"
MODEL = "test/chat-model"
SUMMARY = {
    "summary": "The customer's tent pole arrived broken (order NG-123456).",
    "key_points": ["Order NG-123456", "Tent pole arrived broken"],
    "customer_goal": "Get the broken tent pole sorted out.",
    "next_action": "Send a replacement pole.",
}


def tool_reply(name, arguments):
    call = {
        "id": "call_x",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    return {"choices": [{"index": 0, "message": message}]}


def text_reply(content):
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]}


class FakeEndpoint(http.server.BaseHTTPRequestHandler):
    """A minimal OpenAI-compatible server: `/models` lists `served`, `/chat/completions` answers
    tool turns from `script` in order and summary requests (with `response_format`) with SUMMARY.
    `status` set → every request gets that error (the body echoes the key, as some servers do)."""

    served: tuple[str, ...] = (MODEL,)
    script: ClassVar[list[dict]] = []
    status: int | None = None
    seen: ClassVar[list[tuple[str, str, dict]]] = []  # (path, authorization header, body)

    def do_GET(self):
        self._record({})
        if self._failed():
            return
        self._json(200, {"object": "list", "data": [{"id": m} for m in self.served]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._record(body)
        if self._failed():
            return
        if "response_format" in body:
            self._json(200, text_reply(json.dumps(SUMMARY)))
        else:
            self._json(200, self.script.pop(0))

    def _record(self, body):
        self.seen.append((self.path, self.headers.get("Authorization", ""), body))

    def _failed(self) -> bool:
        if self.status is None:
            return False
        self._json(self.status, {"error": {"message": f"Invalid API Key {KEY}"}})
        return True

    def _json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):  # keep the test output clean
        pass


@contextmanager
def endpoint(**config) -> Generator[tuple[str, type[FakeEndpoint]]]:
    handler = type("Endpoint", (FakeEndpoint,), {"seen": [], "script": [], **config})
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1", handler
    finally:
        server.shutdown()
        server.server_close()


def run_hosted_chat(tmp_path, stdin, base_url, **env):
    return subprocess.run(
        [sys.executable, "-m", "intake_agent"],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=tmp_path,  # no .env here: only the variables below apply
        env={
            **os.environ,
            "INTAKE_DATA_DIR": str(tmp_path / "out"),
            "INTAKE_USE_FAKES": "false",
            "INTAKE_LLM_PROVIDER": "openai_compatible",
            "INTAKE_LLM_BASE_URL": base_url,
            "INTAKE_LLM_API_KEY": KEY,
            "INTAKE_LLM_MODEL": MODEL,
            "INTAKE_SUMMARY_MODEL": MODEL,
            "INTAKE_LLM_TIMEOUT_S": "5",
            **env,
        },
        timeout=30,
    )


def test_hosted_provider_holds_the_conversation_and_records_provider_and_model(tmp_path):
    ticket = {
        "order_number": "NG-123456",
        "description": "The tent pole arrived broken",
        "category": "damaged_item",
        "urgency": "high",
    }
    script = [tool_reply("update_ticket", ticket), tool_reply("submit_ticket", {})]
    said = "Order NG-123456, the tent pole arrived broken, it's urgent\nyes\n"
    with endpoint(script=script) as (base_url, server):
        result = run_hosted_chat(tmp_path, said, base_url)

    assert result.returncode == 0, result.stderr
    [path] = (tmp_path / "out").glob("*/*.json")
    record = json.loads(path.read_text())
    assert record["status"] == "complete"
    assert record["ticket"]["order_number"] == "NG-123456"
    assert record["summary"]["generated_by"] == "llm"  # through the hosted adapter too
    models = record["metadata"]["models"]
    assert models == {"chat": f"openai_compatible:{MODEL}", "summary": f"openai_compatible:{MODEL}"}
    paths = [p for p, _, _ in server.seen]
    # Checked once at startup: chat and summary are the same model (one adapter since TASK-022).
    assert paths[:2] == ["/v1/models", "/v1/chat/completions"]
    assert all(auth == f"Bearer {KEY}" for _, auth, _ in server.seen)
    chat_bodies = [body for p, _, body in server.seen if p == "/v1/chat/completions"]
    assert all(body["reasoning_effort"] == "none" for body in chat_bodies)  # thinking off
    assert KEY not in path.read_text() and KEY not in result.stdout + result.stderr


def test_an_empty_reasoning_effort_sends_none_for_models_that_reject_it(tmp_path):
    script = [text_reply("Hi! What's your order number?")] * 2  # prose → one nudge → prose
    with endpoint(script=script) as (base_url, server):
        result = run_hosted_chat(tmp_path, "hello\n", base_url, INTAKE_LLM_REASONING_EFFORT="")

    assert result.returncode == 0, result.stderr
    bodies = [body for p, _, body in server.seen if p == "/v1/chat/completions"]
    assert len(bodies) == 3  # two turn calls and the summary
    assert all("reasoning_effort" not in body for body in bodies)


def test_hosted_model_not_served_stops_startup_naming_the_setting_and_served_models(tmp_path):
    with endpoint(served=("openai/gpt-oss-20b", "whisper-large-v3-turbo")) as (base_url, _):
        result = run_hosted_chat(tmp_path, "", base_url)

    assert result.returncode == 2
    assert "Cannot start" in result.stderr
    assert MODEL in result.stderr and "INTAKE_LLM_MODEL" in result.stderr
    assert "openai/gpt-oss-20b" in result.stderr
    assert "ollama" not in result.stderr.lower()
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "out").exists()


def test_summary_model_not_served_stops_startup_too(tmp_path):
    with endpoint() as (base_url, _):
        result = run_hosted_chat(tmp_path, "", base_url, INTAKE_SUMMARY_MODEL="no/summary-model")

    assert result.returncode == 2
    assert "Cannot start" in result.stderr and "no/summary-model" in result.stderr


def test_rejected_api_key_stops_startup_with_the_fix_and_never_shows_the_key(tmp_path):
    with endpoint(status=401) as (base_url, _):
        result = run_hosted_chat(tmp_path, "", base_url)

    assert result.returncode == 2
    assert "Cannot start" in result.stderr and "INTAKE_LLM_API_KEY" in result.stderr
    assert KEY not in result.stderr + result.stdout
    assert "Traceback" not in result.stderr


# A closed loopback port: the connection is refused at once, nothing leaves the machine.
UNREACHABLE = "http://127.0.0.1:9/v1"


def test_unreachable_endpoint_stops_startup_naming_the_base_url_setting(tmp_path):
    result = run_hosted_chat(tmp_path, "", UNREACHABLE)

    assert result.returncode == 2
    assert "Cannot start" in result.stderr
    assert UNREACHABLE in result.stderr and "INTAKE_LLM_BASE_URL" in result.stderr
    assert "ollama" not in result.stderr.lower()
    assert KEY not in result.stderr
    assert "Traceback" not in result.stderr


def test_endpoint_not_answering_stops_startup_with_the_timeout_setting(tmp_path):
    with socket.socket() as silent:  # accepts the connection (backlog) but never answers
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        base_url = f"http://127.0.0.1:{silent.getsockname()[1]}/v1"
        result = run_hosted_chat(tmp_path, "", base_url, INTAKE_LLM_TIMEOUT_S="0.3")

    assert result.returncode == 2
    assert "Cannot start" in result.stderr
    assert "did not answer within 0.3 s" in result.stderr
    assert "INTAKE_LLM_TIMEOUT_S" in result.stderr and base_url in result.stderr
    assert "ollama" not in result.stderr.lower()
    assert "Traceback" not in result.stderr


def test_unknown_provider_is_an_invalid_configuration(tmp_path):
    result = run_hosted_chat(tmp_path, "", UNREACHABLE, INTAKE_LLM_PROVIDER="openai")

    assert result.returncode == 2
    assert "Invalid configuration" in result.stderr and "INTAKE_LLM_PROVIDER" in result.stderr
    assert KEY not in result.stderr
