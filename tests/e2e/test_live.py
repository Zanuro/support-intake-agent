"""Smoke test of the deployed demo (`make test-live`, marker `live`; needs the internet).

Checks the deployed page and health endpoint. Conversation requests, including the automatic
start on page load, are blocked in Chromium so repeated checks preserve visitors' daily starts.
"""

import os

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.live

LIVE_URL = os.environ.get("INTAKE_LIVE_URL", "https://nimbus-intake-demo.vercel.app")
SPENDS_QUOTA = ("**/api/start", "**/api/turn", "**/api/transcribe", "**/api/end")


def test_the_live_demo_loads_and_reports_healthy(page: Page):
    for pattern in SPENDS_QUOTA:
        page.route(pattern, lambda route: route.abort())
    uncaught: list[str] = []
    page.on("pageerror", lambda error: uncaught.append(str(error)))

    page.goto(LIVE_URL)

    expect(page).to_have_title("Nimbus Gear support intake")
    expect(page.get_by_role("button", name="Resume from JSON")).to_be_visible()
    health = page.request.get(f"{LIVE_URL}/api/health")
    assert health.status == 200
    body = health.json()
    assert (body["ok"], body["mode"], body["problems"]) == (True, "hosted", [])
    expect(page.locator("#model-name")).to_contain_text(body["chat_model"])
    assert uncaught == []
