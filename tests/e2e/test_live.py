"""Smoke test of the deployed demo (`make test-live`, marker `live`; needs the internet).

Loads the page and reads /api/health only. Health lists the models (no tokens) and the greeting is
code-written (no model call); turns, transcriptions and ends are blocked, so the test never
spends the demo's shared free model quota.
"""

import os

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.live

LIVE_URL = os.environ.get("INTAKE_LIVE_URL", "https://nimbus-intake-demo.vercel.app")
SPENDS_QUOTA = ("**/api/turn", "**/api/transcribe", "**/api/end")


def test_the_live_demo_loads_greets_and_reports_healthy(page: Page):
    for pattern in SPENDS_QUOTA:
        page.route(pattern, lambda route: route.abort())
    uncaught: list[str] = []
    page.on("pageerror", lambda error: uncaught.append(str(error)))

    page.goto(LIVE_URL)

    expect(page).to_have_title("Nimbus Gear support intake")
    expect(page.locator("#transcript li.msg.agent").first).to_contain_text(
        "Nimbus Gear support", timeout=30_000
    )
    expect(page.locator("#banner")).to_be_hidden()
    expect(page.locator("#model-name")).not_to_have_text("…")
    expect(page.locator("#model-name")).not_to_have_text("(unknown)")
    health = page.request.get(f"{LIVE_URL}/api/health")
    assert health.status == 200
    body = health.json()
    assert (body["ok"], body["mode"], body["problems"]) == (True, "hosted", [])
    assert uncaught == []
