"""The customer's paths through the page by text, on the offline demo (`make web`).

The offline Fake model proposes each whole message as the field it is asking for (order number,
description, kind of problem, urgency, in that order), so every expectation here is deterministic;
read-backs, closing lines, rejections and the ticket come from the real code.
"""

import json
import re

import pytest
from playwright.sync_api import Page, Request, expect

from intake_agent.agent.messages import Line, line
from intake_agent.web.app import EMPTY_MESSAGE, MAX_MESSAGE_CHARS, MESSAGE_TOO_LONG
from tests.e2e.conftest import Chat, Server

pytestmark = pytest.mark.e2e

ORDER = "NG-123456"
DESCRIPTION = "The tent pole snapped the first time I set it up"
TICKET_ID = re.compile(r"TKT-[0-9A-Z]{6}")
FORMAT_HINT = "NG- followed by 6 digits"
READ_BACK = line(Line.READ_BACK_OPENING, "en")


def to_read_back(chat: Chat, order: str = ORDER) -> str:
    return chat.converse(order, DESCRIPTION, "broken", "asap")


def turn_requests(page: Page) -> list[Request]:
    sent: list[Request] = []
    page.on("request", lambda r: sent.append(r) if r.url.endswith("/api/turn") else None)
    return sent


def downloaded_record(chat: Chat) -> tuple[str, dict]:
    with chat.page.expect_download() as download:
        chat.page.locator("#download").click()
    path = download.value.path()
    return download.value.suggested_filename, json.loads(path.read_text())


def test_happy_path_files_a_ticket_and_the_record_downloads_as_json(chat: Chat):
    expect(chat.message).to_be_focused()  # the customer can type at once
    assert chat.say(ORDER).startswith("Thanks, noted. What went wrong")
    expect(chat.field("order number")).to_have_text(ORDER)
    expect(chat.page.locator("#status")).to_have_text("in progress")

    read_back = chat.converse(DESCRIPTION, "broken", "asap")

    assert read_back.startswith(READ_BACK)
    assert "a damaged item, with high urgency" in read_back
    expect(chat.page.locator("#phase")).to_have_text("Phase: confirming")
    expect(chat.field("kind of problem")).to_have_text("a damaged item")
    expect(chat.field("urgency")).to_have_text("high urgency")

    closing = chat.say("yes")

    found = TICKET_ID.search(closing)
    assert found is not None, closing
    ticket_id = found.group()
    assert "your ticket is submitted" in closing
    expect(chat.page.locator("#ticket-id")).to_have_text(f"Ticket {ticket_id}")
    expect(chat.page.locator("#status")).to_have_text("complete")
    expect(chat.notes.last).to_have_text("The conversation has ended. Start a new one any time.")
    expect(chat.message).to_be_disabled()
    expect(chat.page.locator("#end-conversation")).to_be_disabled()
    name, record = downloaded_record(chat)
    assert name == f"conversation-{record['conversation_id']}.json"
    assert (record["status"], record["close_reason"]) == ("complete", "confirmed")
    ticket = record["ticket"]
    assert ticket["ticket_id"] == ticket_id
    assert (ticket["order_number"], ticket["description"]) == (ORDER, DESCRIPTION)
    assert (ticket["category"], ticket["urgency"]) == ("damaged_item", "high")
    assert record["summary"]["summary"]
    shown = json.loads(chat.page.locator("#record-json").text_content() or "")
    assert shown == record
    assert chat.log.console_errors == []  # no failed resource, no script error


def test_an_invalid_order_number_is_re_asked_with_the_format(chat: Chat):
    reply = chat.say("12")

    assert reply.startswith("Sorry, 12 doesn't work.") and FORMAT_HINT in reply
    expect(chat.field("order number")).to_have_text("missing")
    assert chat.say("ng 123 456").startswith("Thanks, noted.")  # spoken-style, normalised
    expect(chat.field("order number")).to_have_text(ORDER)


def test_a_correction_after_the_read_back_is_read_back_again_and_filed(chat: Chat):
    to_read_back(chat)

    again = chat.say("no, the order is NG-654321")

    assert again.startswith(READ_BACK) and "Order NG-654321." in again
    expect(chat.field("order number")).to_have_text("NG-654321")
    urgency = chat.say("the urgency is critical, not high")
    assert urgency.startswith(READ_BACK) and "with critical urgency" in urgency
    chat.say("yes")
    _, record = downloaded_record(chat)
    assert (record["ticket"]["order_number"], record["ticket"]["urgency"]) == (
        "NG-654321",
        "critical",
    )


def test_an_off_topic_message_accepts_nothing_and_the_intake_carries_on(chat: Chat):
    reply = chat.say("What's the weather like in Paris today")

    assert FORMAT_HINT in reply  # the order number is asked for again
    expect(chat.field("order number")).to_have_text("missing")
    expect(chat.page.locator("#status")).to_have_text("in progress")
    assert chat.say(ORDER).startswith("Thanks, noted.")


def test_markup_in_a_message_is_shown_as_text_never_run(chat: Chat):
    attack = "<img src=x onerror=window.__pwned=1>"

    reply = chat.say(attack)

    expect(chat.customer.last).to_have_text(attack)
    assert attack in reply  # echoed by the Fake's rejection line, still as text
    assert chat.page.evaluate("window.__pwned") is None
    assert chat.page.locator("#transcript img").count() == 0


def test_an_empty_or_blank_message_is_not_sent(chat: Chat):
    sent = turn_requests(chat.page)

    chat.send_button.click()
    chat.message.fill("   \n  ")
    chat.message.press("Enter")

    assert sent == []
    expect(chat.customer).to_have_count(0)
    expect(chat.message).to_be_enabled()
    # The API refuses one anyway (a client that skips the page's check).
    token = chat.page.evaluate("state.token")
    refused = chat.page.request.post(
        f"{chat.server.url}/api/turn", data={"token": token, "text": "   "}
    )
    assert (refused.status, refused.json()) == (
        400,
        {"error": "empty_message", "line": EMPTY_MESSAGE},
    )
    assert chat.say(ORDER).startswith("Thanks, noted.")


def test_the_message_box_stops_at_the_server_limit(chat: Chat):
    chat.message.fill("x" * (MAX_MESSAGE_CHARS + 200))

    assert len(chat.message.input_value()) == MAX_MESSAGE_CHARS  # maxlength
    chat.message.press("Enter")
    chat.wait_idle()
    expect(chat.customer).to_have_count(1)
    expect(chat.agent.last).to_contain_text(FORMAT_HINT)  # sent and answered


def test_an_over_long_message_is_refused_by_the_page_and_by_the_api(chat: Chat):
    sent = turn_requests(chat.page)
    too_long = "y" * (MAX_MESSAGE_CHARS + 1)
    chat.page.evaluate("document.getElementById('message').removeAttribute('maxlength')")

    chat.message.fill(too_long)
    chat.message.press("Enter")

    line_shown = MESSAGE_TOO_LONG.format(limit=MAX_MESSAGE_CHARS)
    expect(chat.notes.last).to_have_text(line_shown)
    assert sent == []
    assert chat.message.input_value() == too_long  # kept for the customer to shorten
    token = chat.page.evaluate("state.token")
    refused = chat.page.request.post(
        f"{chat.server.url}/api/turn", data={"token": token, "text": too_long}
    )
    assert (refused.status, refused.json()) == (
        413,
        {"error": "message_too_long", "line": line_shown},
    )


SPOKEN_LANGS = """
window.__spoken = [];
localStorage.setItem("speak-replies", "true");
window.speechSynthesis.speak = (u) => window.__spoken.push([u.lang, u.text]);
"""


def test_a_spanish_customer_gets_spanish_read_back_and_goodbye_spoken_in_spanish(
    page: Page, server: Server
):
    page.add_init_script(SPOKEN_LANGS)
    chat = Chat(page, server).open()

    chat.converse(ORDER, "La tienda de campaña llegó rota y tiene un agujero", "dañado")
    read_back = chat.say("alta")
    closing = chat.say("sí")

    assert read_back.startswith(line(Line.READ_BACK_OPENING, "es"))
    assert "con urgencia alta" in read_back
    assert closing.startswith("Gracias, su ticket está enviado.")
    spoken = page.evaluate("window.__spoken")
    assert spoken[0][0] == "en-US"  # the greeting, before any Spanish

    def lang_of(start: str) -> str:  # ids are spelled out when spoken, so match the start
        return next(lang for lang, text in spoken if text.startswith(start))

    assert lang_of(line(Line.READ_BACK_OPENING, "es")) == "es-ES"
    assert lang_of("Gracias") == "es-ES"
    assert chat.log.uncaught == []


def test_a_knowledge_base_question_is_answered_with_its_sources(chat: Chat):
    answer = chat.say("How long do refunds take?")

    assert 'From our "Refund policy" article' in answer
    expect(chat.agent.last.locator(".heard")).to_have_text("Sources: Refund policy")
    chat.say(ORDER)
    expect(chat.agent.last.locator(".heard")).to_have_count(0)  # only under that turn's answer


def test_goodbye_mid_intake_closes_abandoned_with_the_missing_fields(chat: Chat):
    chat.say(ORDER)

    closing = chat.say("bye")

    assert "not submitted yet" in closing
    assert "description, kind of problem and urgency" in closing
    expect(chat.page.locator("#status")).to_have_text("abandoned")
    expect(chat.page.locator("#phase")).to_have_text("Phase: closed (customer left)")
    expect(chat.page.locator("#ticket-id")).to_have_text("No ticket filed (abandoned)")
    expect(chat.message).to_be_disabled()
    _, record = downloaded_record(chat)
    assert (record["status"], record["ticket"]) == ("abandoned", None)
    assert record["missing_fields"] == ["description", "category", "urgency"]


def test_end_conversation_closes_it_abandoned_with_the_record(chat: Chat):
    chat.say(ORDER)

    chat.page.locator("#end-conversation").click()

    expect(chat.page.locator("#phase")).to_have_text("Phase: closed (input ended)")
    expect(chat.page.locator("#status")).to_have_text("abandoned")
    expect(chat.page.locator("#outcome")).to_be_visible()
    _, record = downloaded_record(chat)
    assert (record["status"], record["close_reason"]) == ("abandoned", "input_ended")
    assert record["draft"]["order_number"] == ORDER


@pytest.mark.parametrize("finished", [False, True], ids=["mid-intake", "after-a-ticket"])
def test_new_conversation_resets_the_page(chat: Chat, finished: bool):
    if finished:
        to_read_back(chat)
        chat.say("yes")
    else:
        chat.converse(ORDER, DESCRIPTION)

    chat.page.locator("#new-conversation").click()

    expect(chat.agent).to_have_count(1)
    expect(chat.agent.first).to_contain_text("Nimbus Gear support")
    expect(chat.customer).to_have_count(0)
    expect(chat.notes).to_have_count(0)
    expect(chat.page.locator("#status")).to_have_text("in progress")
    expect(chat.field("order number")).to_have_text("missing")
    expect(chat.page.locator("#outcome")).to_be_hidden()
    expect(chat.page.locator("#ticket-id")).to_have_text("")
    expect(chat.message).to_be_enabled()
    expect(chat.message).to_be_focused()
    assert chat.say(DESCRIPTION).startswith("Sorry,")  # a fresh intake asks for the order first


def test_enter_spam_and_double_clicks_send_a_message_once(chat: Chat):
    sent = turn_requests(chat.page)
    held = []
    chat.page.route("**/api/turn", lambda route: held.append(route))  # held until released
    chat.message.fill(ORDER)

    for _ in range(5):
        chat.page.keyboard.press("Enter")
    chat.send_button.click(force=True)
    expect(chat.message).to_be_disabled()
    held[0].continue_()
    chat.page.unroute("**/api/turn")
    chat.wait_idle()

    assert len(sent) == 1
    expect(chat.customer).to_have_count(1)
    chat.message.fill(DESCRIPTION)
    chat.send_button.dblclick()
    chat.wait_idle()
    assert len(sent) == 2
    expect(chat.customer).to_have_count(2)
    expect(chat.agent.last).to_contain_text("What kind of problem")  # the token still works


def test_resume_downloaded_unfinished_record(chat: Chat):
    chat.converse(ORDER, DESCRIPTION)
    chat.page.locator("#end-conversation").click()
    expect(chat.page.locator("#download")).to_be_visible()
    _, record = downloaded_record(chat)
    chat.page.locator("#resume-file").set_input_files(
        {
            "name": "unfinished.json",
            "mimeType": "application/json",
            "buffer": json.dumps(record).encode(),
        },
        timeout=2000,
    )
    expect(chat.field("description")).to_have_text(DESCRIPTION)
    expect(chat.message).to_be_enabled()
    chat.converse("broken", "asap", "yes")
    expect(chat.page.locator("#status")).to_have_text("complete")
