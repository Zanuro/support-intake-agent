"""Push-to-talk through the page: Chromium's fake microphone records a real WebM clip, the page
uploads it to /api/transcribe and sends what was heard as a turn.

`voice_server` hears "NG-123456" in any real WebM upload (tests/e2e/apps.py); the plain offline
server's Fake recogniser hears nothing, as `make web` does.
"""

import json

import pytest
from playwright.sync_api import BrowserContext, expect

from intake_agent.web.app import DIDNT_CATCH, NOT_SURE
from tests.e2e.conftest import Chat, Server, new_chat

pytestmark = pytest.mark.e2e

HOLD_MS = 800  # longer than the page's 300 ms tap threshold
MIC_UNAVAILABLE = "The microphone isn't available here"
NETWORK_PROBLEM = "I couldn't reach the server. Please check your connection and try again."


def mic_chat(open_context, server: Server, *, allowed: bool = True) -> Chat:
    context: BrowserContext = open_context(permissions=["microphone"] if allowed else [])
    return new_chat(context, server).open()


def hold_to_talk(chat: Chat) -> None:
    mic = chat.page.locator("#mic")
    expect(mic).to_be_enabled()
    mic.hover()
    chat.page.mouse.down()
    expect(mic).to_have_class("mic recording")
    expect(chat.page.locator("#hint")).to_contain_text("Listening")
    chat.page.wait_for_timeout(HOLD_MS)
    chat.page.mouse.up()


def test_hold_to_talk_sends_what_was_heard_as_a_spoken_turn(open_context, voice_server: Server):
    chat = mic_chat(open_context, voice_server)

    hold_to_talk(chat)
    chat.wait_idle()

    expect(chat.customer.last).to_have_text("NG-123456(spoken)")
    expect(chat.agent.last).to_contain_text("What went wrong")
    expect(chat.field("order number")).to_have_text("NG-123456")
    expect(chat.page.locator("#mic")).to_have_attribute("aria-pressed", "false")
    chat.page.locator("#end-conversation").click()
    expect(chat.page.locator("#outcome")).to_be_visible()
    record = json.loads(chat.page.locator("#record-json").text_content() or "")
    spoken = record["turns"][1]
    assert spoken["text"] == "NG-123456" and spoken["stt"]["confidence"] == 0.95
    assert record["metadata"]["models"]["stt"] == "e2e-stt"
    assert chat.log.uncaught == []


def test_a_tap_starts_hands_free_recording_and_a_second_tap_sends_it(
    open_context, voice_server: Server
):
    chat = mic_chat(open_context, voice_server)
    mic = chat.page.locator("#mic")

    mic.click()
    expect(mic).to_have_class("mic recording")
    chat.page.wait_for_timeout(HOLD_MS)
    mic.click()
    chat.wait_idle()

    expect(chat.customer.last).to_have_text("NG-123456(spoken)")
    expect(chat.agent.last).to_contain_text("What went wrong")


def test_nothing_heard_asks_again_and_typing_still_works(open_context, server: Server):
    chat = mic_chat(open_context, server)  # the offline Fake recogniser hears nothing

    hold_to_talk(chat)
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(DIDNT_CATCH)
    expect(chat.customer).to_have_count(0)
    assert chat.say("NG-123456").startswith("Thanks, noted.")


def test_unsure_words_wait_in_the_box_for_the_customer_to_check(open_context, server: Server):
    chat = mic_chat(open_context, server)
    unsure = {"text": "NG-123465", "language": "en", "line": NOT_SURE, "stt": None, "token": None}
    chat.page.route("**/api/transcribe", lambda route: route.fulfill(json=unsure))

    hold_to_talk(chat)
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(NOT_SURE)
    expect(chat.message).to_have_value("NG-123465")
    expect(chat.customer).to_have_count(0)  # nothing sent yet
    chat.message.fill("NG-123456")
    chat.message.press("Enter")
    chat.wait_idle()
    expect(chat.agent.last).to_contain_text("What went wrong")


def test_a_denied_microphone_says_so_and_typing_still_works(open_context, server: Server):
    chat = mic_chat(open_context, server, allowed=False)

    chat.page.locator("#mic").click()

    expect(chat.notes.last).to_contain_text(MIC_UNAVAILABLE)
    expect(chat.page.locator("#mic")).to_be_disabled()
    expect(chat.page.locator("#hint")).to_have_text("Type your answers below.")
    assert chat.say("NG-123456").startswith("Thanks, noted.")
    assert chat.log.uncaught == []


def test_an_upload_lost_on_the_network_says_so_and_the_mic_still_works(
    open_context, voice_server: Server
):
    chat = mic_chat(open_context, voice_server)
    chat.page.route("**/api/transcribe", lambda route: route.abort())

    hold_to_talk(chat)
    chat.wait_idle()

    expect(chat.notes.last).to_have_text(NETWORK_PROBLEM)
    chat.page.unroute("**/api/transcribe")
    hold_to_talk(chat)
    chat.wait_idle()
    expect(chat.agent.last).to_contain_text("What went wrong")
