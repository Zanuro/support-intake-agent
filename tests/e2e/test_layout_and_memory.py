"""The page on a phone, and memory across conversations on the web (INTAKE_MEMORY=files)."""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import Chat, Server, new_chat

pytestmark = pytest.mark.e2e

PHONE = {  # a Pixel 5-sized touch screen
    "viewport": {"width": 393, "height": 727},
    "device_scale_factor": 2.75,
    "is_mobile": True,
    "has_touch": True,
}
ORDER = "NG-246810"
DESCRIPTION = "The stove leaks gas from the valve"
TICKET_ID = re.compile(r"TKT-[0-9A-Z]{6}")


def test_on_a_phone_the_page_fits_and_a_conversation_works_by_touch(open_context, server: Server):
    chat = new_chat(open_context(**PHONE), server).open()
    page = chat.page

    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0, f"the page scrolls sideways by {overflow}px"
    for control in ("#message", "#send", "#mic", "#new-conversation"):
        box = page.locator(control).bounding_box()
        assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= 393, control
        assert box["height"] >= 24, f"{control} is too small to tap"
    chat.message.tap()
    chat.message.fill(ORDER)
    chat.send_button.tap()
    chat.wait_idle()
    expect(chat.agent.last).to_contain_text("What went wrong")
    panel = page.locator("#fields")
    panel.scroll_into_view_if_needed()
    expect(chat.field("order number")).to_be_in_viewport()
    expect(chat.field("order number")).to_have_text(ORDER)
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    assert chat.log.uncaught == []


def test_a_returning_customer_is_recalled_by_their_order_number(page, memory_server: Server):
    chat = Chat(page, memory_server).open()
    expect(page.locator("#memory-note")).to_be_visible()  # the page says what is kept
    closing = chat.converse(ORDER, DESCRIPTION, "broken", "asap", "yes")
    found = TICKET_ID.search(closing)
    assert found is not None, closing
    first_ticket = found.group()

    page.locator("#new-conversation").click()
    expect(chat.agent).to_have_count(1)
    recall = chat.say(ORDER)

    assert first_ticket in recall
    assert "same issue" in recall.lower() or "something new" in recall.lower()
    assert DESCRIPTION not in recall  # an order number alone never reads out the issue (024)
    assert chat.log.uncaught == []
