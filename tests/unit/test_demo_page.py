"""The /demo page is generated from the kept records: the video, then per conversation what it
shows, its transcript and a link to its record. Customer and model text is escaped."""

from intake_agent.demo.page import PageEntry, render_page, stack_line
from intake_agent.demo.spec import DemoConversation
from intake_agent.domain.record import ConversationRecord

AT = "2026-12-06T10:00:00Z"
MODELS = {
    "chat": "qwen3:8b",
    "summary": "qwen3:8b",
    "stt": "faster-whisper:small",
    "tts": "kokoro:kokoro-v1.0.int8.onnx",
}


def entry(attempt: int = 1, text: str = "Order <b>NG-123456</b> & more") -> PageEntry:
    conversation = DemoConversation.model_validate(
        {
            "name": "happy_path",
            "title": "Happy path",
            "shows": ["Read-back & a spoken yes"],
            "spoken": ["Yes."],
            "expected": {"status": "complete", "close_reasons": ["confirmed"]},
        }
    )
    record = ConversationRecord.model_validate(
        {
            "conversation_id": "c1",
            "channel": "voice",
            "status": "complete",
            "close_reason": "confirmed",
            "started_at": AT,
            "ticket": {
                "ticket_id": "TKT-2RJQKH",
                "order_number": "NG-123456",
                "description": "Broken",
                "category": "damaged_item",
                "urgency": "high",
            },
            "turns": [
                {"index": 0, "role": "agent", "text": "Hi.", "at": AT},
                {"index": 1, "role": "customer", "text": text, "at": AT},
            ],
            "metadata": {"app_version": "1", "prompt_version": "1", "models": MODELS, "caps": {}},
        }
    )
    return PageEntry(conversation=conversation, record=record, attempt=attempt)


def test_the_stack_line_names_the_local_models_from_the_record():
    assert stack_line(MODELS) == (
        "qwen3:8b via Ollama, faster-whisper small and Kokoro (kokoro-v1.0.int8.onnx), "
        "all running locally"
    )


def test_the_page_plays_the_video_with_its_poster_and_links_back_to_the_live_chat():
    page = render_page([entry()])

    assert '<video controls preload="metadata" poster="poster.png"' in page
    assert '<source src="nimbus-demo.mp4" type="video/mp4">' in page
    assert '<a href="/">' in page
    assert "qwen3:8b via Ollama" in page


def test_each_conversation_has_what_it_shows_its_transcript_and_its_record():
    page = render_page([entry()])

    assert "Happy path" in page and "Read-back &amp; a spoken yes" in page
    assert '<a href="records/happy_path.json">' in page
    assert "TKT-2RJQKH" in page and "complete" in page
    assert "Order &lt;b&gt;NG-123456&lt;/b&gt; &amp; more" in page  # escaped, not markup
    assert "<b>NG-123456</b>" not in page


def test_the_page_says_how_many_attempts_a_recording_took():
    assert "recorded on the first attempt" in render_page([entry(attempt=1)])
    assert "recorded on attempt 3 (2 earlier runs" in render_page([entry(attempt=3)])
    assert "recorded on attempt 2 (1 earlier run " in render_page([entry(attempt=2)])


def test_a_slot_for_the_web_walkthrough_shows_only_when_its_video_is_there():
    page = render_page([entry()])

    assert '<section id="walkthrough" class="demo-section" hidden>' in page
    assert 'fetch("web-walkthrough.mp4", { method: "HEAD" })' in page


def test_a_returning_customer_s_section_names_the_earlier_ticket_it_was_linked_to():
    plain = entry()
    linked = plain.model_copy(
        update={"record": plain.record.model_copy(update={"related_ticket_ids": ["TKT-68R968"]})}
    )

    assert "linked to earlier ticket <strong>TKT-68R968</strong>" in render_page([linked])
    assert "linked to earlier ticket" not in render_page([plain])


def test_the_page_says_memory_starts_blank_for_every_recording():
    assert "memory starts blank for every recording" in render_page([entry()])


def test_each_conversation_has_its_own_short_video():
    page = render_page([entry()])

    assert '<source src="clips/happy_path.mp4" type="video/mp4">' in page
