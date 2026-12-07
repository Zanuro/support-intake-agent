"""Failures the customer can meet, through the page. Real failures where a server can produce them
(broken configuration, invalid setting, rate limit, tampered token); `page.route` injects the
ones the offline server can't (a 500, a lost connection, a slow answer, a garbled body).

In every case: a sensible line, no crash, no stack trace or secret on the page, and the
conversation either carries on or can be restarted.
"""

import json

import pytest
from playwright.sync_api import Page, Route, expect

from intake_agent.web.app import TOO_MANY_REQUESTS, UNAVAILABLE
from intake_agent.web.errors import INTERNAL_LINE, SESSION_EXPIRED
from tests.e2e.conftest import SESSION_SECRET, Chat, Server, ServerFactory

pytestmark = pytest.mark.e2e

ORDER = "NG-123456"
DESCRIPTION = "The tent pole snapped the first time I set it up"
DEMO_UNAVAILABLE = "The demo is temporarily unavailable. Please try again later."
NETWORK_PROBLEM = "I couldn't reach the server. Please check your connection and try again."
NEVER_ON_THE_PAGE = ("Traceback", "Exception", "INTAKE_", SESSION_SECRET, 'File "')


def page_text_is_clean(page: Page) -> None:
    text = page.locator("body").inner_text()
    leaked = [s for s in NEVER_ON_THE_PAGE if s in text]
    assert leaked == [], f"the page shows {leaked}"


def assert_unavailable_page(page: Page) -> None:
    expect(page.locator("#banner")).to_be_visible()
    expect(page.locator("#banner")).to_have_text(DEMO_UNAVAILABLE)
    for control in ("#message", "#send", "#mic", "#new-conversation", "#end-conversation"):
        expect(page.locator(control)).to_be_disabled()
    expect(page.locator("#transcript li.pending")).to_have_count(0)
    expect(page.locator("#model-name")).to_have_text("(unknown)")
    page_text_is_clean(page)


def test_a_demo_deployed_without_its_key_and_secret_shows_the_unavailable_banner(
    page: Page, broken_server: Server
):
    chat = Chat(page, broken_server)

    page.goto(broken_server.url)

    assert_unavailable_page(page)
    expect(chat.agent).to_have_count(0)
    health = page.request.get(f"{broken_server.url}/api/health")
    assert health.status == 503
    problems = " ".join(health.json()["problems"])
    assert "INTAKE_SESSION_SECRET" in problems and "INTAKE_LLM_API_KEY" in problems
    start = page.request.post(f"{broken_server.url}/api/start")
    assert (start.status, start.json()["line"]) == (503, UNAVAILABLE)
    assert chat.log.uncaught == []


def test_make_web_with_an_invalid_setting_serves_the_unavailable_banner(
    page: Page, servers: ServerFactory
):
    invalid = servers(INTAKE_WEB_REQUESTS_PER_MINUTE="0")  # must be ≥ 1
    chat = Chat(page, invalid)

    page.goto(invalid.url)

    assert_unavailable_page(page)
    health = page.request.get(f"{invalid.url}/api/health")
    assert health.status == 503
    assert "web_requests_per_minute" in " ".join(health.json()["problems"])
    assert chat.log.uncaught == []


def fail_with(status: int, body: str, content_type: str = "application/json"):
    def handler(route: Route) -> None:
        route.fulfill(status=status, body=body, content_type=content_type)

    return handler


def assert_retry_works(chat: Chat, unsent: str) -> None:
    """The message that failed waits in the box: pressing Send again sends it, the conversation
    carries on with the same token."""
    expect(chat.message).to_be_enabled()
    expect(chat.message).to_have_value(unsent)
    chat.page.unroute("**/api/turn")
    chat.send_button.click()
    chat.wait_idle()
    expect(chat.agent.last).to_contain_text("What went wrong")
    expect(chat.field("order number")).to_have_text(ORDER)


def test_a_server_error_on_a_turn_shows_the_apology_and_the_message_can_be_resent(chat: Chat):
    body = json.dumps({"error": "internal", "line": INTERNAL_LINE})  # the API's own 500
    chat.page.route("**/api/turn", fail_with(500, body))

    chat.message.fill(ORDER)
    chat.message.press("Enter")
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(INTERNAL_LINE)
    page_text_is_clean(chat.page)
    assert_retry_works(chat, ORDER)


def test_a_platform_error_page_is_not_shown_raw(chat: Chat):
    trace = 'Traceback (most recent call last):\n  File "/var/task/api/index.py"'
    chat.page.route("**/api/turn", fail_with(502, trace, "text/plain"))

    chat.message.fill(ORDER)
    chat.message.press("Enter")
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(DEMO_UNAVAILABLE)
    page_text_is_clean(chat.page)
    assert_retry_works(chat, ORDER)


def test_a_garbled_success_answer_is_handled_like_an_error(chat: Chat):
    chat.page.route("**/api/turn", fail_with(200, "<html>captive portal</html>", "text/html"))

    chat.message.fill(ORDER)
    chat.message.press("Enter")
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(DEMO_UNAVAILABLE)
    assert_retry_works(chat, ORDER)


def test_a_lost_connection_says_so_and_the_message_can_be_resent(chat: Chat):
    chat.page.route("**/api/turn", lambda route: route.abort("internetdisconnected"))

    chat.message.fill(ORDER)
    chat.message.press("Enter")
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(NETWORK_PROBLEM)
    assert_retry_works(chat, ORDER)


def test_an_answer_lost_after_the_server_ran_the_turn_can_be_resent_safely(chat: Chat):
    def run_then_drop(route: Route) -> None:
        route.fetch()  # the server runs the turn...
        route.abort("connectionreset")  # ...and the answer never arrives

    chat.page.route("**/api/turn", run_then_drop)
    chat.message.fill(ORDER)
    chat.message.press("Enter")
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(NETWORK_PROBLEM)
    assert_retry_works(chat, ORDER)  # the token is the one before the lost turn: no harm done
    assert chat.say(DESCRIPTION).startswith("Thanks, noted. What kind of problem")


def test_a_slow_answer_shows_progress_and_locks_the_controls_until_it_comes(chat: Chat):
    held: list[Route] = []
    chat.page.route("**/api/turn", lambda route: held.append(route))

    chat.message.fill(ORDER)
    chat.message.press("Enter")

    expect(chat.page.locator("#transcript li.pending")).to_have_text("…")
    for control in ("#message", "#send", "#mic", "#new-conversation", "#end-conversation"):
        expect(chat.page.locator(control)).to_be_disabled()
    chat.page.wait_for_timeout(1500)
    expect(chat.page.locator("#transcript li.pending")).to_have_count(1)
    held[0].continue_()
    chat.wait_idle()
    expect(chat.agent.last).to_contain_text("What went wrong")
    expect(chat.message).to_be_enabled()
    expect(chat.message).to_be_focused()


def test_the_rate_limit_answer_asks_to_wait_and_keeps_the_conversation(
    page: Page, limited_server: Server
):
    chat = Chat(page, limited_server).open()  # request 1 of 3 this minute
    chat.converse(ORDER, DESCRIPTION)  # 2 and 3

    reply = chat.say("broken")  # 4: over the limit

    assert reply == TOO_MANY_REQUESTS
    expect(chat.message).to_be_enabled()
    expect(chat.message).to_have_value("broken")  # waiting to be resent
    expect(chat.page.locator("#status")).to_have_text("in progress")
    expect(chat.field("description")).to_have_text(DESCRIPTION)
    response = page.request.post(f"{limited_server.url}/api/start")
    assert response.status == 429 and int(response.headers["retry-after"]) > 0


def test_a_tampered_token_ends_the_conversation_and_a_new_one_starts_cleanly(chat: Chat):
    def tamper(route: Route) -> None:
        payload = json.loads(route.request.post_data or "{}")
        token = payload["token"]
        payload["token"] = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
        route.continue_(post_data=json.dumps(payload))

    chat.say(ORDER)
    chat.page.route("**/api/turn", tamper)

    reply = chat.say(DESCRIPTION)

    assert reply == SESSION_EXPIRED
    expect(chat.message).to_be_disabled()
    expect(chat.page.locator("#new-conversation")).to_be_enabled()
    page_text_is_clean(chat.page)
    chat.page.unroute("**/api/turn")
    chat.page.locator("#new-conversation").click()
    expect(chat.agent).to_have_count(1)
    expect(chat.message).to_be_enabled()
    assert chat.say(ORDER).startswith("Thanks, noted.")


def test_a_failed_start_can_be_retried_with_new_conversation(page: Page, server: Server):
    page.route("**/api/start", lambda route: route.abort("internetdisconnected"))
    chat = Chat(page, server)

    page.goto(server.url)

    expect(chat.notes.last).to_have_text(NETWORK_PROBLEM)
    expect(chat.message).to_be_disabled()
    expect(page.locator("#new-conversation")).to_be_enabled()
    page.unroute("**/api/start")
    page.locator("#new-conversation").click()
    expect(chat.agent.first).to_contain_text("Nimbus Gear support")
    assert chat.say(ORDER).startswith("Thanks, noted.")
    assert chat.log.uncaught == []


def test_daily_limit_shows_reset_in_the_visitors_time_zone(page: Page, server: Server):
    page.route(
        "**/api/start",
        lambda route: route.fulfill(
            status=429,
            content_type="application/json",
            headers={"Retry-After": "60", "Date": "Mon, 07 Dec 2026 23:59:00 GMT"},
            body=json.dumps({"error": "daily_start_limit", "line": "Resets at 00:00 UTC."}),
        ),
    )
    page.goto(server.url)
    expected = page.evaluate("""
        new Date('2026-12-08T00:00:00Z').toLocaleString(undefined,
            { dateStyle: 'medium', timeStyle: 'short' })
    """)
    expect(page.locator("#transcript")).to_contain_text(f"Your local reset time is {expected}.")
