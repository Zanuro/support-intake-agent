"""Optional bot protection through the page (TASK-033): with both Turnstile keys set, the page
renders the widget and sends its token with the start. Cloudflare's widget script is stubbed by
route interception and the server's siteverify call is answered in process (`apps.turnstile_app`),
so nothing leaves 127.0.0.1."""

import pytest
from playwright.sync_api import Page, Request, Route, expect

from intake_agent.web.app import BOT_CHECK_FAILED
from tests.e2e.apps import PASSING_TOKEN
from tests.e2e.conftest import Chat, Server, ServerFactory

pytestmark = pytest.mark.e2e

TURNSTILE_APP = "tests.e2e.apps:turnstile_app"
SITE_KEY = "0x4AAAAAAA-e2e-site-key"
TURNSTILE_SCRIPT = "https://challenges.cloudflare.com/turnstile/**"
# Cloudflare's widget API, reduced to what the page uses: render() hands a token to the callback
# (window.turnstileToken, set by a test, else the passing one); reset() hands the next one.
STUB_WIDGET = """
window.turnstile = {
  render(element, options) {
    window.turnstileOptions = options;
    element.dataset.sitekey = options.sitekey;
    element.textContent = "bot check (stub)";
    setTimeout(() => options.callback(window.turnstileToken || "PASSING"), 20);
    return "stub-widget";
  },
  reset() {
    window.turnstileResets = (window.turnstileResets || 0) + 1;
    setTimeout(() => window.turnstileOptions.callback(window.turnstileToken || "PASSING"), 20);
  },
};
""".replace("PASSING", PASSING_TOKEN)


@pytest.fixture(scope="session")
def turnstile_server(servers: ServerFactory) -> Server:
    return servers(
        TURNSTILE_APP,
        INTAKE_TURNSTILE_SITE_KEY=SITE_KEY,
        INTAKE_TURNSTILE_SECRET="e2e-turnstile-secret-not-real",
    )


def stub_turnstile(page: Page) -> list[str]:
    """Serves the stub widget instead of Cloudflare's script; the URLs it was asked for."""
    asked: list[str] = []

    def serve(route: Route) -> None:
        asked.append(route.request.url)
        route.fulfill(status=200, content_type="text/javascript", body=STUB_WIDGET)

    page.route(TURNSTILE_SCRIPT, serve)
    return asked


def start_bodies(page: Page) -> list[str]:
    bodies: list[str] = []

    def keep(request: Request) -> None:
        if request.url.endswith("/api/start"):
            bodies.append(request.post_data or "")

    page.on("request", keep)
    return bodies


def test_with_bot_protection_the_widget_renders_and_its_token_starts_the_conversation(
    page: Page, turnstile_server: Server
):
    asked = stub_turnstile(page)
    bodies = start_bodies(page)

    chat = Chat(page, turnstile_server).open()

    expect(page.locator("#bot-check")).to_be_visible()
    expect(page.locator("#bot-check")).to_have_attribute("data-sitekey", SITE_KEY)
    assert len(asked) == 1 and "render=explicit" in asked[0]
    assert PASSING_TOKEN in bodies[0]
    chat.say("NG-123456")  # turns need no token
    expect(chat.field("order number")).to_have_text("NG-123456")
    assert chat.log.uncaught == []


def test_a_new_conversation_waits_for_a_fresh_token(page: Page, turnstile_server: Server):
    stub_turnstile(page)
    bodies = start_bodies(page)
    chat = Chat(page, turnstile_server).open()

    page.locator("#new-conversation").click()

    expect(chat.agent.first).to_contain_text("Nimbus Gear support")
    expect(chat.message).to_be_enabled()
    assert len(bodies) == 2 and all(PASSING_TOKEN in body for body in bodies)
    assert page.evaluate("window.turnstileResets") >= 1  # a token works once


def test_a_token_turnstile_refuses_shows_the_line_and_no_conversation(
    page: Page, turnstile_server: Server
):
    stub_turnstile(page)
    page.add_init_script("window.turnstileToken = 'a-token-cloudflare-refuses'")
    chat = Chat(page, turnstile_server)

    page.goto(turnstile_server.url)

    expect(chat.notes.last).to_have_text(BOT_CHECK_FAILED)
    expect(chat.message).to_be_disabled()
    expect(chat.agent).to_have_count(0)
    expect(page.locator("#new-conversation")).to_be_enabled()  # the customer can try again
    assert chat.log.uncaught == []


def test_without_bot_protection_no_widget_and_no_call_to_cloudflare(page: Page, server: Server):
    asked = stub_turnstile(page)

    Chat(page, server).open()

    expect(page.locator("#bot-check")).to_be_hidden()
    assert asked == []
