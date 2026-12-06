"""Browser end-to-end tests of the web demo (TASK-028): the real page and API, served by uvicorn as
`make web` serves them, driven by Chromium through Playwright. Offline Fakes only: no model, no
key, no network beyond 127.0.0.1.

Each server is a subprocess on a free port with its own environment (never the developer's
INTAKE_* variables), started once per session the first time a test asks for it and stopped at
the end. After every test the server log must hold no traceback and the page no uncaught error.
"""

import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from playwright.sync_api import Browser, BrowserContext, ConsoleMessage, Page, expect

REPO_ROOT = Path(__file__).resolve().parents[2]
SESSION_SECRET = "e2e-session-secret-not-for-production"
LOCAL_APP = "intake_agent.web.composition:local_app"  # what `make web` runs
VOICE_APP = "tests.e2e.apps:voice_app"
STARTUP_TIMEOUT_S = 30.0
OFFLINE_ENV = {
    "INTAKE_USE_FAKES": "true",
    "INTAKE_SESSION_SECRET": SESSION_SECRET,
    "INTAKE_MEMORY": "off",
    "INTAKE_LLM_API_KEY": "",
    "INTAKE_WEB_REQUESTS_PER_MINUTE": "10000",  # the 429 test has its own server
    "INTAKE_WEB_STARTS_PER_DAY": "10000",  # every test starts conversations from 127.0.0.1
    "INTAKE_LOG_LEVEL": "INFO",
}
# Variables a developer's shell may carry that would point a server at real services.
FOREIGN_PREFIXES = ("INTAKE_", "DATABASE_URL", "POSTGRES_URL", "UPSTASH_", "KV_")
# Signs of a crash in the server log (the API's own last line of defence logs "unexpected ...").
CRASH_SIGNS = ("Traceback", "unexpected ", "Exception in ASGI application")
# Chromium's fake microphone (a beeping tone); permission is granted per context, so a context
# without it is a customer who said no (NotAllowedError). The full Chromium build in new headless
# mode ("chromium" channel) is used: the headless shell refuses the fake device even when granted.
CHROMIUM_ARGS = ["--use-fake-device-for-media-stream"]
CHROMIUM_CHANNEL = "chromium"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass
class Server:
    """A uvicorn subprocess serving the page and API."""

    url: str
    process: subprocess.Popen[bytes]
    log_path: Path

    def log(self) -> str:
        return self.log_path.read_text(errors="replace")

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)


def start_server(app: str, env: dict[str, str], log_path: Path) -> Server:
    port = _free_port()
    clean = {k: v for k, v in os.environ.items() if not k.startswith(FOREIGN_PREFIXES)}
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "--factory",
        app,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    log_file = log_path.open("wb")
    process = subprocess.Popen(
        command,
        cwd=REPO_ROOT,  # the page is served from public/, relative to the repo root
        env={**clean, **env},
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    log_file.close()
    server = Server(url=f"http://127.0.0.1:{port}", process=process, log_path=log_path)
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"the server exited at startup:\n{server.log()}")
        try:
            httpx.get(f"{server.url}/api/health", timeout=1.0)  # any answer: it is serving
            return server
        except httpx.TransportError:
            time.sleep(0.1)
    server.stop()
    raise RuntimeError(f"the server did not answer within {STARTUP_TIMEOUT_S} s:\n{server.log()}")


ServerFactory = Callable[..., Server]


@pytest.fixture(scope="session")
def servers(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ServerFactory]:
    """Starts a server per (app, environment) on first use; all stopped at the end."""
    started: dict[tuple[str, tuple[tuple[str, str], ...]], Server] = {}

    def get(app: str = LOCAL_APP, **env: str) -> Server:
        merged = {**OFFLINE_ENV, **env}
        key = (app, tuple(sorted(merged.items())))
        if key not in started:
            log_path = tmp_path_factory.mktemp("server") / "server.log"
            started[key] = start_server(app, merged, log_path)
        return started[key]

    yield get
    for server in started.values():
        server.stop()


@pytest.fixture(scope="session")
def server(servers: ServerFactory) -> Server:
    """The offline demo as `make web` serves it."""
    return servers()


@pytest.fixture(autouse=True)
def no_server_crash(servers: ServerFactory, request: pytest.FixtureRequest) -> Iterator[None]:
    """After each test, no server it used logged a traceback."""
    yield
    for name in (
        "server",
        "voice_server",
        "limited_server",
        "broken_server",
        "memory_server",
        "turnstile_server",
    ):
        if name in request.fixturenames:
            used = request.getfixturevalue(name)
            crash = next((sign for sign in CRASH_SIGNS if sign in used.log()), None)
            assert crash is None, f"{name} logged {crash!r}:\n{used.log()[-3000:]}"


@pytest.fixture(scope="session")
def base_url() -> None:
    """Replaces pytest-base-url's fixture (it warns under pytest 9): every test opens its server's
    URL itself."""
    return None


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict) -> dict:
    return {**browser_type_launch_args, "args": CHROMIUM_ARGS, "channel": CHROMIUM_CHANNEL}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict) -> dict:
    return {**browser_context_args, "accept_downloads": True}


@dataclass
class PageLog:
    """What the page reported: uncaught errors and console errors."""

    uncaught: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)


def watch(page: Page) -> PageLog:
    log = PageLog()
    page.on("pageerror", lambda error: log.uncaught.append(str(error)))

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            log.console_errors.append(f"{message.text} @ {message.location.get('url', '')}")

    page.on("console", on_console)
    return log


AGENT = "#transcript li.msg.agent:not(.pending)"
CUSTOMER = "#transcript li.msg.customer:not(.pending)"
NOTE = "#transcript li.msg.note"
PENDING = "#transcript li.pending"


class Chat:
    """The page as a customer uses it: real typing, clicks and key presses."""

    def __init__(self, page: Page, server: Server) -> None:
        self.page = page
        self.server = server
        self.log = watch(page)

    def open(self) -> "Chat":
        self.page.goto(self.server.url)
        expect(self.page.locator(AGENT).first).to_contain_text("Nimbus Gear support")
        expect(self.message).to_be_enabled()
        return self

    @property
    def message(self):
        return self.page.locator("#message")

    @property
    def send_button(self):
        return self.page.locator("#send")

    @property
    def agent(self):
        return self.page.locator(AGENT)

    @property
    def customer(self):
        return self.page.locator(CUSTOMER)

    @property
    def notes(self):
        return self.page.locator(NOTE)

    @property
    def banner(self):
        return self.page.locator("#banner")

    def field(self, label: str):
        """The ticket panel's value for a field label, e.g. "order number"."""
        return self.page.locator("#fields dt", has_text=label).locator(
            "xpath=following-sibling::dd[1]"
        )

    def say(self, text: str) -> str:
        """Type a message, press Enter, wait for the answer; the agent's last reply."""
        replies = self.agent.count()
        notes = self.notes.count()
        self.message.click()
        self.message.press_sequentially(text) if len(text) < 80 else self.message.fill(text)
        self.message.press("Enter")
        self.wait_idle()
        if self.notes.count() > notes and self.agent.count() == replies:
            return self.notes.last.inner_text()
        expect(self.agent).not_to_have_count(replies)
        return self.agent.last.inner_text()

    def wait_idle(self) -> None:
        expect(self.page.locator(PENDING)).to_have_count(0, timeout=15_000)

    def converse(self, *lines: str) -> str:
        reply = ""
        for line in lines:
            reply = self.say(line)
        return reply


@pytest.fixture
def chat(page: Page, server: Server) -> Iterator[Chat]:
    """The offline demo opened in a fresh browser context, greeting shown."""
    opened = Chat(page, server).open()
    yield opened
    assert opened.log.uncaught == [], f"uncaught page errors: {opened.log.uncaught}"


def new_chat(context: BrowserContext, server: Server) -> Chat:
    return Chat(context.new_page(), server)


@pytest.fixture
def open_context(browser: Browser) -> Iterator[Callable[..., BrowserContext]]:
    """Extra browser contexts (mobile, microphone allowed or not), closed after the test."""
    made: list[BrowserContext] = []

    def make(**options: Any) -> BrowserContext:
        context = browser.new_context(**options)
        made.append(context)
        return context

    yield make
    for context in made:
        context.close()


@pytest.fixture(scope="session")
def voice_server(servers: ServerFactory) -> Server:
    """The offline demo whose recogniser hears "NG-123456" in every real WebM recording."""
    return servers(VOICE_APP)


@pytest.fixture(scope="session")
def limited_server(servers: ServerFactory) -> Server:
    """The offline demo with a soft limit of 3 conversation requests a minute per client."""
    return servers(INTAKE_WEB_REQUESTS_PER_MINUTE="3")


@pytest.fixture(scope="session")
def broken_server(servers: ServerFactory) -> Server:
    """Hosted mode deployed without its API key or session secret: health 503, no conversations.
    Nothing is called: the missing settings are found before any request to the endpoint."""
    return servers(
        INTAKE_USE_FAKES="false",
        INTAKE_LLM_PROVIDER="openai_compatible",
        INTAKE_LLM_BASE_URL="http://127.0.0.1:9/v1",  # never reached; a closed port if it were
        INTAKE_SESSION_SECRET="",
    )


@pytest.fixture(scope="session")
def memory_server(servers: ServerFactory, tmp_path_factory: pytest.TempPathFactory) -> Server:
    """The offline demo remembering returning customers in a throwaway folder (INTAKE_MEMORY=files;
    the live demo uses Postgres behind the same port, covered by the store tests)."""
    folder = tmp_path_factory.mktemp("memory")
    return servers(INTAKE_MEMORY="files", INTAKE_MEMORY_DIR=str(folder))
