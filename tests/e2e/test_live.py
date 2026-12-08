"""Smoke test of the deployed demo (`make test-live`, marker `live`; needs the internet).

Checks the deployed page and health endpoint. Conversation requests, including the automatic
start on page load, are blocked in Chromium so repeated checks preserve visitors' daily starts.

The page asks for a password (TASK-057). Without one the test checks only that it is asked for;
with the password in INTAKE_LIVE_PASSWORD it also loads the page. The password is never printed.
"""

import os
from collections.abc import Iterator

import pytest
from playwright.sync_api import APIRequestContext, Browser, Page, Playwright, expect

pytestmark = pytest.mark.live

LIVE_URL = os.environ.get("INTAKE_LIVE_URL", "https://nimbus-intake-demo.vercel.app")
LIVE_PASSWORD = os.environ.get("INTAKE_LIVE_PASSWORD", "")
SPENDS_QUOTA = ("**/api/start", "**/api/turn", "**/api/transcribe", "**/api/end")


@pytest.fixture
def anonymous(playwright: Playwright) -> Iterator[APIRequestContext]:
    request = playwright.request.new_context(base_url=LIVE_URL)
    yield request
    request.dispose()


def test_the_live_demo_asks_for_a_password_but_health_stays_open(anonymous: APIRequestContext):
    for path in ("/", "/app.js", "/stats.html", "/api/stats"):
        refused = anonymous.get(path, max_redirects=0)
        assert refused.status == 401, path
        assert refused.headers["www-authenticate"].startswith("Basic "), path
    health = anonymous.get("/api/health")
    assert health.status == 200
    body = health.json()
    assert (body["ok"], body["mode"], body["problems"]) == (True, "hosted", [])


def test_the_recorded_demos_open_without_the_password(anonymous: APIRequestContext):
    """TASK-068: the README's demo video link works for anyone; the chat stays behind it."""
    gallery = anonymous.get("/demo/")
    assert gallery.status == 200
    assert "nimbus-demo.mp4" in gallery.text()
    video = anonymous.head("/demo/web-walkthrough.mp4")
    assert video.status == 200
    assert anonymous.get("/demo/../app.js", max_redirects=0).status in (401, 404)


@pytest.fixture
def signed_in(browser: Browser) -> Iterator[Page]:
    if not LIVE_PASSWORD:
        pytest.skip("set INTAKE_LIVE_PASSWORD to the page password to load the live page")
    context = browser.new_context(http_credentials={"username": "demo", "password": LIVE_PASSWORD})
    yield context.new_page()
    context.close()


def test_the_live_demo_loads_with_the_password_and_reports_healthy(signed_in: Page):
    page = signed_in
    for pattern in SPENDS_QUOTA:
        page.route(pattern, lambda route: route.abort())
    uncaught: list[str] = []
    page.on("pageerror", lambda error: uncaught.append(str(error)))

    page.goto(LIVE_URL)

    expect(page).to_have_title("Nimbus Gear support intake")
    expect(page.get_by_role("button", name="Resume from JSON")).to_be_visible()
    health = page.request.get(f"{LIVE_URL}/api/health")
    assert health.status == 200
    expect(page.locator("#model-name")).to_contain_text(health.json()["chat_model"])
    assert page.request.get(f"{LIVE_URL}/app.js").status == 200
    assert uncaught == []
