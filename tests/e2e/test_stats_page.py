"""The usage stats page (TASK-033): linked from the demo's footer, shows /api/stats as one row per
day. The offline server has stats off; `page.route` stands in for a deployment with stats on and
for a stats store that is down."""

import json

import pytest
from playwright.sync_api import Page, Route, expect

from intake_agent.web.app import STATS_UNAVAILABLE
from tests.e2e.conftest import Chat, Server

pytestmark = pytest.mark.e2e

TWO_DAYS = {
    "enabled": True,
    "days": [
        {
            "day": "2026-12-06",
            "conversations_started": 7,
            "conversations_finished": {"complete": 4, "abandoned": 2},
            "turns": 41,
            "errors": {"llm/rate_limited": 3, "llm/model_fallback": 2},
            "model_fallbacks": 2,
            "rate_limited": 1,
            "recall_hits": 2,
            "refused": {"too_many_requests": 1},
            "degraded": {},
        },
        {
            "day": "2026-12-05",
            "conversations_started": 1,
            "conversations_finished": {},
            "turns": 3,
            "errors": {},
            "model_fallbacks": 0,
            "rate_limited": 0,
            "recall_hits": 0,
            "refused": {},
            "degraded": {},
        },
    ],
}


def serve_stats(page: Page, status: int, body: dict) -> None:
    def answer(route: Route) -> None:
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    page.route("**/api/stats", answer)


def test_the_footer_links_to_the_stats_page_which_says_stats_are_off(chat: Chat, page: Page):
    page.locator(".site-footer a", has_text="Usage stats").click()

    expect(page).to_have_url(f"{chat.server.url}/stats.html")
    expect(page.locator("#stats-state")).to_have_text("Stats are switched off for this deployment.")
    expect(page.locator("#stats-table")).to_be_hidden()


def test_stats_show_one_row_per_day_with_the_breakdowns(page: Page, server: Server):
    serve_stats(page, 200, TWO_DAYS)

    page.goto(f"{server.url}/stats.html")

    rows = page.locator("#stats-rows tr")
    expect(rows).to_have_count(2)
    first = rows.first.locator("th, td")
    expect(first.nth(0)).to_have_text("2026-12-06")
    expect(first.nth(1)).to_have_text("7")
    expect(first.nth(2)).to_have_text("4 complete, 2 abandoned")
    expect(first.nth(3)).to_have_text("41")
    expect(first.nth(7)).to_have_text("3 llm/rate_limited, 2 llm/model_fallback")
    expect(rows.nth(1).locator("td").nth(1)).to_have_text("0")  # nothing finished that day
    expect(page.locator("#stats-state")).to_be_hidden()


def test_a_stats_store_that_is_down_shows_the_line(page: Page, server: Server):
    serve_stats(page, 503, {"error": "stats_unavailable", "line": STATS_UNAVAILABLE})

    page.goto(f"{server.url}/stats.html")

    expect(page.locator("#stats-state")).to_have_text(STATS_UNAVAILABLE)
    expect(page.locator("#stats-table")).to_be_hidden()


def test_the_stats_page_fits_a_phone(page: Page, server: Server):
    serve_stats(page, 200, TWO_DAYS)
    page.set_viewport_size({"width": 375, "height": 740})

    page.goto(f"{server.url}/stats.html")

    expect(page.locator("#stats-rows tr")).to_have_count(2)
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 375  # the table scrolls inside its box, not the page
