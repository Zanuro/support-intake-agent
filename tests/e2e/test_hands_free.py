"""Hands-free voice on the page (TASK-032): with the toggle on, the microphone opens after each
reply and a level detector stops the recording once the customer is quiet, then uploads it as
push-to-talk does. Chromium's fake microphone plays a WAV file made here (silence and a
speech-like tone, or silence only), looped; nothing is recorded from a real microphone.
"""

import math
import struct
import time
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Playwright, expect

from tests.e2e.conftest import CHROMIUM_CHANNEL, Chat, Server, new_chat

pytestmark = pytest.mark.e2e

RATE = 48_000
MIC_UNAVAILABLE = "The microphone isn't available here"
NETWORK_PROBLEM = "I couldn't reach the server. Please check your connection and try again."
NO_SPEECH_HEARD = "I didn't hear anything, so the microphone is off."


def write_wav(path: Path, parts: list[tuple[str, float]]) -> Path:
    """16-bit mono WAV: ("talk", s) is a 160 Hz voice-like buzz with syllable-like bursts (so the
    browser's noise suppression keeps it), ("quiet", s) digital silence."""
    samples: list[int] = []
    for kind, seconds in parts:
        for i in range(round(seconds * RATE)):
            t = i / RATE
            if kind == "talk":
                envelope = 0.55 + 0.45 * math.sin(2 * math.pi * 4 * t)  # ~4 syllables a second
                voice = sum(math.sin(2 * math.pi * 160 * k * t) / k for k in (1, 2, 3, 4))
                samples.append(round(9000 * envelope * voice))
            else:
                samples.append(0)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return path


def fake_mic_browser(playwright: Playwright, wav: Path) -> Browser:
    return playwright.chromium.launch(
        channel=CHROMIUM_CHANNEL,
        args=["--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={wav}"],
    )


@pytest.fixture(scope="module")
def talking_browser(playwright: Playwright, tmp_path_factory) -> Iterator[Browser]:
    """A microphone where the customer says something for 1.5 s, then is quiet for 4 s."""
    wav = write_wav(
        tmp_path_factory.mktemp("mic") / "talk.wav", [("quiet", 1.0), ("talk", 1.5), ("quiet", 4.0)]
    )
    browser = fake_mic_browser(playwright, wav)
    yield browser
    browser.close()


@pytest.fixture(scope="module")
def silent_browser(playwright: Playwright, tmp_path_factory) -> Iterator[Browser]:
    """A microphone that hears nothing at all."""
    wav = write_wav(tmp_path_factory.mktemp("mic") / "quiet.wav", [("quiet", 12.0)])
    browser = fake_mic_browser(playwright, wav)
    yield browser
    browser.close()


def hands_free_chat(browser: Browser, server: Server, *, allowed: bool = True) -> Chat:
    context = browser.new_context(permissions=["microphone"] if allowed else [])
    chat = new_chat(context, server).open()
    chat.page.locator("#hands-free").check()  # the click the browser needs before listening
    return chat


def count_uploads(chat: Chat) -> list[str]:
    uploads: list[str] = []
    chat.page.on(
        "request",
        lambda request: uploads.append(request.url) if "transcribe" in request.url else None,
    )
    return uploads


def test_hands_free_sends_when_the_customer_stops_talking_and_listens_again(
    talking_browser: Browser, voice_server: Server
):
    started = time.monotonic()
    chat = hands_free_chat(talking_browser, voice_server)
    mic = chat.page.locator("#mic")

    expect(mic).to_have_class("mic recording")  # opened by itself: no press
    expect(chat.page.locator("#hint")).to_contain_text("just talk")
    expect(chat.customer.last).to_have_text("NG-123456(spoken)", timeout=15_000)
    expect(chat.agent.last).to_contain_text("What went wrong")
    first_turn_s = time.monotonic() - started

    expect(mic).to_have_class("mic recording")  # and again after the reply
    assert first_turn_s < 12  # stopped by the silence, not by the 30 s limit
    assert chat.log.uncaught == []
    chat.page.context.close()


def test_hands_free_with_nothing_said_closes_the_microphone_and_says_so(
    silent_browser: Browser, server: Server
):
    chat = hands_free_chat(silent_browser, server)
    uploads = count_uploads(chat)
    mic = chat.page.locator("#mic")
    expect(mic).to_have_class("mic recording")

    expect(chat.notes.last).to_contain_text(NO_SPEECH_HEARD, timeout=15_000)

    expect(mic).to_have_attribute("aria-pressed", "false")
    assert uploads == []  # nothing was sent
    assert chat.say("NG-123456").startswith("Thanks, noted.")  # typing still works
    chat.page.context.close()


def test_hands_free_with_a_denied_microphone_says_so_and_switches_itself_off(
    talking_browser: Browser, server: Server
):
    chat = hands_free_chat(talking_browser, server, allowed=False)

    expect(chat.notes.last).to_contain_text(MIC_UNAVAILABLE)
    expect(chat.page.locator("#hands-free")).not_to_be_checked()
    expect(chat.page.locator("#hands-free")).to_be_disabled()
    expect(chat.page.locator("#mic")).to_be_disabled()
    assert chat.say("NG-123456").startswith("Thanks, noted.")
    assert chat.log.uncaught == []
    chat.page.context.close()


def test_a_hands_free_upload_lost_on_the_network_says_so_and_leaves_the_microphone_off(
    talking_browser: Browser, voice_server: Server
):
    context = talking_browser.new_context(permissions=["microphone"])
    chat = new_chat(context, voice_server).open()
    chat.page.route("**/api/transcribe", lambda route: route.abort())
    chat.page.locator("#hands-free").check()

    expect(chat.notes.last).to_have_text(NETWORK_PROBLEM, timeout=15_000)

    chat.page.wait_for_timeout(1500)
    expect(chat.page.locator("#mic")).to_have_attribute("aria-pressed", "false")
    expect(chat.page.locator("#hands-free")).to_be_checked()  # on again after the next reply
    context.close()


def test_switching_hands_free_off_while_listening_drops_the_recording(
    silent_browser: Browser, server: Server
):
    chat = hands_free_chat(silent_browser, server)
    uploads = count_uploads(chat)
    expect(chat.page.locator("#mic")).to_have_class("mic recording")

    chat.page.locator("#hands-free").uncheck()

    expect(chat.page.locator("#mic")).to_have_attribute("aria-pressed", "false")
    chat.page.wait_for_timeout(500)
    assert uploads == []
    assert chat.notes.count() == 0
    chat.page.context.close()


def test_speaking_interrupts_a_browser_reply(talking_browser: Browser, voice_server: Server):
    context = talking_browser.new_context(permissions=["microphone"])
    context.add_init_script("""Object.defineProperty(window, 'speechSynthesis', {value: {
        speaking: true, pending: false, cancel() { this.speaking = false; }, speak() {}
    }});""")
    chat = new_chat(context, voice_server).open()
    chat.page.evaluate("window.speechSynthesis.speaking = true")
    chat.page.locator("#hands-free").check()
    expect(chat.customer.last).to_have_text("NG-123456(spoken)", timeout=12_000)
    assert chat.page.evaluate("window.speechSynthesis.speaking") is False
    context.close()
