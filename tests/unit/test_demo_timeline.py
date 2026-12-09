"""The pure half of the demo video: which audio goes with which turn, what the ticket panel shows
at each turn, how a caption wraps and how long each frame stays on screen."""

from pathlib import Path

import pytest

from intake_agent.demo.timeline import (
    Beat,
    Panel,
    UnpairedAudioError,
    beat_seconds,
    pair_audio,
    panel_at,
    wrap_caption,
)
from intake_agent.domain.record import ConversationRecord

AT = "2026-12-06T10:00:00Z"


def turn(index, role, text):
    return {"index": index, "role": role, "text": text, "at": AT}


def record(**changes) -> ConversationRecord:
    base = {
        "conversation_id": "c1",
        "channel": "voice",
        "status": "complete",
        "close_reason": "confirmed",
        "started_at": AT,
        "ticket": {
            "ticket_id": "TKT-2RJQKH",
            "order_number": "NG-123457",
            "description": "Boots in the wrong size",
            "category": "wrong_item",
            "urgency": "medium",
        },
        "turns": [
            turn(0, "agent", "Hi, what's your order number?"),
            turn(1, "customer", "My order number is NG12345."),
            turn(2, "agent", "That needs 6 digits, like NG-123456."),
            turn(3, "customer", "Sorry, it is NG123457. Boots in the wrong size, high urgency."),
            turn(4, "agent", "Read-back… high urgency. Correct?"),
            turn(5, "customer", "Actually, the urgency is medium, not high."),
            turn(6, "agent", "Read-back… medium urgency. Correct?"),
            turn(7, "customer", "Yes."),
            turn(8, "agent", "Submitted: TKT-2RJQKH."),
        ],
        "field_events": [
            {
                "turn": 1,
                "field": "order_number",
                "proposed": "NG-12345",
                "accepted": False,
                "reason_code": "wrong_length",
            },
            {"turn": 3, "field": "order_number", "proposed": "NG-123457", "accepted": True},
            {
                "turn": 3,
                "field": "description",
                "proposed": "Boots in the wrong size",
                "accepted": True,
            },
            {"turn": 3, "field": "category", "proposed": "wrong item", "accepted": True},
            {"turn": 3, "field": "urgency", "proposed": "high", "accepted": True},
            {"turn": 5, "field": "urgency", "proposed": "medium", "accepted": True},
        ],
        "metadata": {"app_version": "1", "prompt_version": "1", "models": {}, "caps": {}},
    }
    return ConversationRecord.model_validate(base | changes)


CLIPS = [Path(f"clips/{n:02d}.wav") for n in range(1, 5)]
REPLIES = [Path(f"replies/reply-{n:03d}.wav") for n in range(1, 6)]


def test_turns_take_the_clips_and_replies_in_order_greeting_first():
    beats = pair_audio(record(), CLIPS, REPLIES)

    assert [(b.turn, b.role, b.audio.name) for b in beats] == [
        (0, "agent", "reply-001.wav"),
        (1, "customer", "01.wav"),
        (2, "agent", "reply-002.wav"),
        (3, "customer", "02.wav"),
        (4, "agent", "reply-003.wav"),
        (5, "customer", "03.wav"),
        (6, "agent", "reply-004.wav"),
        (7, "customer", "04.wav"),
        (8, "agent", "reply-005.wav"),
    ]
    assert beats[1].text == "My order number is NG12345."


def test_an_extra_reply_means_a_line_outside_the_transcript_was_spoken_so_the_run_is_unusable():
    """E.g. "Sorry, I didn't catch that": spoken by the voice channel, not a turn of the record."""
    with pytest.raises(UnpairedAudioError, match="6 reply files for 5 agent turns"):
        pair_audio(record(), CLIPS, [*REPLIES, Path("replies/reply-006.wav")])


def test_a_clip_that_never_became_a_turn_makes_the_run_unusable():
    with pytest.raises(UnpairedAudioError, match="5 customer clips for 4 customer turns"):
        pair_audio(record(), [*CLIPS, Path("clips/05.wav")], REPLIES)


def test_the_panel_starts_empty_and_in_progress():
    panel = panel_at(record(), 0)

    assert panel == Panel(status="in progress", rows=[], notes=[], ticket_id=None)


def test_a_refused_value_shows_as_a_note_on_the_agent_turn_that_answers_it():
    assert panel_at(record(), 1).notes == []  # the customer is still speaking
    panel = panel_at(record(), 2)

    assert panel.rows == []
    assert panel.notes == ["refused order number NG-12345 (wrong length)"]


def test_accepted_values_fill_the_panel_validated_and_labelled():
    panel = panel_at(record(), 4)

    assert [(r.label, r.value) for r in panel.rows] == [
        ("Order", "NG-123457"),
        ("What happened", "Boots in the wrong size"),
        ("Category", "wrong item"),
        ("Urgency", "high"),
    ]
    assert panel.notes == []


def test_a_correction_replaces_the_value_and_says_what_it_replaced():
    panel = panel_at(record(), 6)

    assert ("Urgency", "medium") in [(r.label, r.value) for r in panel.rows]
    assert panel.notes == ["urgency changed: high → medium"]


def test_the_last_turn_shows_the_final_status_and_the_ticket_id():
    panel = panel_at(record(), 8)

    assert panel.status == "complete" and panel.ticket_id == "TKT-2RJQKH"
    assert panel_at(record(), 7).status == "in progress"


def test_a_knowledge_base_lookup_shows_the_article_it_found():
    lookups = [
        {
            "turn": 3,
            "query": "refund time",
            "article_ids": ["refund-policy"],
            "top_score": 3.2,
            "titles": ["Refund policy"],
        }
    ]

    assert "looked up: Refund policy" in panel_at(record(kb_lookups=lookups), 4).notes


def test_a_long_description_is_shortened_in_the_panel():
    long = "The zipper of my sleeping bag broke on the first night and the slider came off too"
    events = [{"turn": 1, "field": "description", "proposed": long, "accepted": True}]

    (row,) = panel_at(record(field_events=events), 2).rows
    assert len(row.value) <= 40 and row.value.endswith("…")


def test_captions_wrap_on_words_within_the_width():
    lines = wrap_caption("Let me read your ticket back. Order NG-264810.", width=20, max_lines=5)

    assert lines == ["Let me read your", "ticket back. Order", "NG-264810."]


def test_a_caption_too_long_for_the_frame_ends_with_an_ellipsis():
    lines = wrap_caption("one two three four five six seven eight", width=10, max_lines=2)

    assert lines == ["one two", "three…"]


def test_a_frame_lasts_its_audio_plus_a_pause_rounded_up_to_whole_video_frames():
    assert beat_seconds(2.31, pause_s=0.5, frame_s=0.1) == pytest.approx(2.9)
    assert beat_seconds(2.0, pause_s=0.5, frame_s=0.1) == pytest.approx(2.5)


def test_beats_carry_everything_a_frame_needs():
    beat = pair_audio(record(), CLIPS, REPLIES)[-1]

    assert isinstance(beat, Beat)
    assert beat.speaker == "Agent" and beat.panel.ticket_id == "TKT-2RJQKH"
    assert pair_audio(record(), CLIPS, REPLIES)[1].speaker == "Customer"


def test_a_conversation_opens_with_its_title_card_then_one_segment_per_turn():
    from intake_agent.demo.timeline import TITLE_SECONDS, conversation_segments

    beats = pair_audio(record(), CLIPS, REPLIES)
    durations = {path: 2.0 for path in [*CLIPS, *REPLIES]}

    title, *turns = conversation_segments(
        beats,
        durations,
        title="Invalid order number, then a correction",
        shows=["A refused order number", "A correction"],
        label="2 / 3",
        name="messy_correction",
    )

    assert title.kind == "title" and title.seconds == TITLE_SECONDS and title.audio is None
    assert title.heading == "Invalid order number, then a correction"
    assert title.lines == ["A refused order number", "A correction"]
    assert [s.heading for s in turns[:2]] == ["Agent", "Customer"]
    assert turns[1].audio == CLIPS[0] and turns[1].lines == ["My order number is NG12345."]
    assert all(s.seconds == pytest.approx(2.6) for s in turns)
    assert turns[-1].panel is not None and turns[-1].panel.ticket_id == "TKT-2RJQKH"
    assert all(s.label == "2 / 3" for s in [title, *turns])
    assert {s.conversation for s in [title, *turns]} == {"Invalid order number, then a correction"}
    assert {s.name for s in [title, *turns]} == {"messy_correction"}  # its own clip


def test_a_turn_without_a_measured_audio_length_is_a_labelled_error():
    from intake_agent.demo.timeline import conversation_segments

    beats = pair_audio(record(), CLIPS, REPLIES)

    with pytest.raises(UnpairedAudioError, match=r"no audio length for replies/reply-001\.wav"):
        conversation_segments(beats, {}, title="t", shows=["s"], label="1 / 1", name="t")


# --- memory on the panel (TASK-027) ------------------------------------------------------------


def returning(same_issue: bool | None = True) -> ConversationRecord:
    """A returning customer: turn 1 gives the order number, agent turn 2 says the recall and asks,
    turn 3 answers it, agent turn 4 reads back, turn 5 confirms, agent turn 6 closes."""
    linked = ["TKT-68R968"] if same_issue else []
    return record(
        turns=[
            turn(0, "agent", "Hi, what's your order number?"),
            turn(1, "customer", "My order number is NG-482913, email hiker@example.com."),
            turn(2, "agent", "I see you contacted us earlier today… same issue, or new?"),
            turn(3, "customer", "Yes, it's the same stove."),
            turn(4, "agent", "Read-back… Correct?"),
            turn(5, "customer", "Yes."),
            turn(6, "agent", "Submitted: TKT-2RJQKH."),
        ],
        field_events=[
            {"turn": 1, "field": "order_number", "proposed": "NG-482913", "accepted": True},
        ],
        recall={
            "contacts": [
                {
                    "conversation_id": "earlier",
                    "closed_at": AT,
                    "status": "complete",
                    "ticket_id": "TKT-68R968",
                    "category": "damaged_item",
                    "issue": "The camping stove leaks gas",
                    "email_matched": True,
                }
            ],
            "asked_turn": 2,
            "same_issue": same_issue,
        },
        related_ticket_ids=linked,
        previous_conversation_ids=["earlier"] if same_issue else [],
    )


def rows(panel: Panel) -> list[tuple[str, str]]:
    return [(r.label, r.value) for r in panel.rows]


def test_nothing_about_memory_shows_before_the_agent_says_the_recall():
    assert all(r.label != "Earlier ticket" for r in panel_at(returning(), 1).rows)


def test_the_recall_turn_shows_the_earlier_ticket_and_a_note_that_memory_found_it():
    panel = panel_at(returning(), 2)

    assert rows(panel)[-1] == ("Earlier ticket", "TKT-68R968 · damaged item")
    assert panel.notes == ["memory: recalled earlier ticket TKT-68R968 (email matches)"]


def test_after_the_customer_says_same_issue_the_panel_shows_the_link():
    panel = panel_at(returning(), 4)

    assert rows(panel)[-1] == ("Earlier ticket", "TKT-68R968 · linked, same issue")
    assert panel.notes == ["same issue: linked to TKT-68R968"]
    last = panel_at(returning(), 6)
    assert rows(last)[-1] == ("Earlier ticket", "TKT-68R968 · linked, same issue")
    assert last.notes == [] and last.ticket_id == "TKT-2RJQKH"


def test_something_new_is_shown_as_not_linked():
    panel = panel_at(returning(same_issue=False), 4)

    assert rows(panel)[-1] == ("Earlier ticket", "TKT-68R968 · damaged item")
    assert panel.notes == ["something new: not linked"]


def test_a_conversation_without_memory_has_no_earlier_ticket_row():
    assert all(r.label != "Earlier ticket" for t in range(9) for r in panel_at(record(), t).rows)


def test_an_earlier_conversation_without_a_ticket_shows_as_an_unfinished_contact():
    unfinished = returning(same_issue=None)
    assert unfinished.recall is not None
    contact = unfinished.recall.contacts[0].model_copy(update={"ticket_id": None, "category": None})
    unfinished.recall.contacts[0] = contact

    panel = panel_at(unfinished, 2)

    assert rows(panel)[-1] == ("Earlier contact", "unfinished")
    assert panel.notes == ["memory: recalled an unfinished earlier request (email matches)"]
