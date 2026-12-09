"""The pure half of the demo video: pair each turn of a stored record with its audio, say what the
ticket panel shows at that turn, wrap captions and time frames.

The file-driven voice channel hears the customer clips in name order and writes every spoken
reply as `reply-001.wav`, … in order. Each clip that was understood is one customer turn and each
reply one agent turn, so a clean run pairs one to one. A line the channel speaks outside the
transcript ("Sorry, I didn't catch that") breaks that, and such a run isn't used.
"""

import contextlib
import math
import textwrap
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from intake_agent.domain.fields import SPECS_BY_NAME, FieldName, InvalidFieldValueError, validate
from intake_agent.domain.record import ConversationRecord, FieldEvent, Speaker, Turn

IN_PROGRESS = "in progress"
SPEAKERS = {Speaker.CUSTOMER: "Customer", Speaker.AGENT: "Agent"}
PANEL_LABELS: dict[FieldName, str] = {
    FieldName.ORDER_NUMBER: "Order",
    FieldName.DESCRIPTION: "What happened",
    FieldName.CATEGORY: "Category",
    FieldName.URGENCY: "Urgency",
    FieldName.CUSTOMER_NAME: "Name",
    FieldName.CONTACT_EMAIL: "Email",
}
EARLIER_TICKET = "Earlier ticket"  # memory across sessions (TASK-027), below the fields
EARLIER_CONTACT = "Earlier contact"  # the same, when that conversation filed no ticket
PANEL_VALUE_CHARS = 40  # a longer value (the description) is shortened with "…"
# Video timing and caption size (scripts/make_demo.py draws 1280x720 frames with these).
TITLE_SECONDS = 3.5  # a conversation's title card
PAUSE_S = 0.6  # silence after each turn's audio
FRAME_S = 0.1  # 10 frames per second: still images, small file
CAPTION_CHARS = 46  # per caption line, at the frame's caption font size
CAPTION_LINES = 9


class UnpairedAudioError(Exception):
    """The run's audio files don't match its turns one to one; the message says how."""


class PanelRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: str
    value: str


class Panel(BaseModel):
    """The live ticket beside a caption: what is filled so far and what just happened."""

    model_config = ConfigDict(frozen=True)

    status: str
    rows: list[PanelRow]
    notes: list[str]  # refused values, corrections, lookups, memory, of the turn answered
    ticket_id: str | None


class Beat(BaseModel):
    """One turn on screen: who speaks, what they say, its audio and the panel meanwhile."""

    model_config = ConfigDict(frozen=True)

    turn: int
    role: Speaker
    speaker: str
    text: str
    audio: Path
    panel: Panel


def pair_audio(
    record: ConversationRecord, clips: Sequence[Path], replies: Sequence[Path]
) -> list[Beat]:
    """Every turn with its audio, in turn order. Raises UnpairedAudioError."""
    said = [t for t in record.turns if t.role is Speaker.CUSTOMER]
    answered = [t for t in record.turns if t.role is Speaker.AGENT]
    if len(clips) != len(said):
        raise UnpairedAudioError(
            f"{len(clips)} customer clips for {len(said)} customer turns: a clip was not "
            "understood (or not reached)"
        )
    if len(replies) != len(answered):
        raise UnpairedAudioError(
            f"{len(replies)} reply files for {len(answered)} agent turns: the voice channel "
            "spoke a line that is not in the transcript"
        )
    audio = {
        **{t.index: clip for t, clip in zip(said, clips, strict=True)},
        **{t.index: reply for t, reply in zip(answered, replies, strict=True)},
    }
    return [_beat(record, t, audio[t.index]) for t in record.turns]


def _beat(record: ConversationRecord, turn: Turn, audio: Path) -> Beat:
    return Beat(
        turn=turn.index,
        role=turn.role,
        speaker=SPEAKERS[turn.role],
        text=turn.text,
        audio=audio,
        panel=panel_at(record, turn.index),
    )


def panel_at(record: ConversationRecord, index: int) -> Panel:
    """The panel while turn `index` is spoken: values accepted in earlier turns, and on an agent
    turn notes on what the customer turn it answers changed."""
    filled: dict[FieldName, str] = {}
    notes: list[str] = []
    since = _previous_agent_turn(record, index)
    for event in record.field_events:
        if event.turn >= index:
            continue
        value = _validated(event)
        answered_now = event.turn > since
        if not event.accepted:
            if answered_now:
                notes.append(_refusal(event))
            continue
        before = filled.get(event.field)
        if answered_now and before is not None and before != value:
            shown = f"{_shown(event.field, before)} → {_shown(event.field, value)}"
            notes.append(f"{_words(event.field)} changed: {shown}")
        filled[event.field] = value
    notes += [
        f"looked up: {', '.join(lookup.titles or lookup.article_ids) or 'nothing found'}"
        for lookup in record.kb_lookups
        if since < lookup.turn < index
    ]
    earlier, memory_notes = _memory(record, index, since)
    last = index == record.turns[-1].index if record.turns else False
    return Panel(
        status=str(record.status) if last else IN_PROGRESS,
        rows=[
            *(
                PanelRow(label=PANEL_LABELS[name], value=_shown(name, filled[name]))
                for name in PANEL_LABELS
                if name in filled
            ),
            *earlier,
        ],
        notes=[*notes, *memory_notes],
        ticket_id=record.ticket.ticket_id if last and record.ticket is not None else None,
    )


def _memory(record: ConversationRecord, index: int, since: int) -> tuple[list[PanelRow], list[str]]:
    """From the agent turn that says the recall (`recall.asked_turn`): the earlier contact, and
    once the customer's answer is read, whether the record was linked to it."""
    recall = record.recall
    if recall is None or recall.asked_turn is None or not recall.contacts:
        return [], []
    asked, answer = recall.asked_turn, recall.asked_turn + 1
    if index < asked:
        return [], []
    contact = recall.contacts[0]
    label = EARLIER_TICKET if contact.ticket_id else EARLIER_CONTACT
    earlier = contact.ticket_id or "unfinished"
    answered = index > answer
    if answered and recall.same_issue:
        value = f"{earlier} · linked, same issue"
    else:
        value = f"{earlier} · {_words(contact.category)}" if contact.category else earlier
    notes = []
    if index == asked:
        matched = " (email matches)" if contact.email_matched else ""
        what = f"earlier ticket {earlier}" if contact.ticket_id else "an unfinished earlier request"
        notes.append(f"memory: recalled {what}{matched}")
    if answered and since < answer and recall.same_issue is not None:
        linked = ", ".join(record.related_ticket_ids or record.previous_conversation_ids)
        notes.append(
            f"same issue: linked to {linked}" if recall.same_issue else "something new: not linked"
        )
    row = PanelRow(label=label, value=textwrap.shorten(value, PANEL_VALUE_CHARS, placeholder="…"))
    return [row], notes


def _previous_agent_turn(record: ConversationRecord, index: int) -> int:
    earlier = [t.index for t in record.turns if t.role is Speaker.AGENT and t.index < index]
    return max(earlier, default=-1)


def _validated(event: FieldEvent) -> str:
    """The value as the domain stores it (the event keeps what the model proposed)."""
    with contextlib.suppress(InvalidFieldValueError):
        return validate(SPECS_BY_NAME[event.field], event.proposed)
    return event.proposed


def _refusal(event: FieldEvent) -> str:
    reason = f" ({_words(event.reason_code)})" if event.reason_code else ""
    return f"refused {_words(event.field)} {event.proposed}{reason}"


def _words(code: str) -> str:
    return code.replace("_", " ")


def _shown(field: FieldName, value: str) -> str:
    """A panel value: enum codes in words (wrong_item → wrong item), long text shortened."""
    if SPECS_BY_NAME[field].value_labels:
        value = _words(value)
    return textwrap.shorten(value, PANEL_VALUE_CHARS, placeholder="…")


def wrap_caption(text: str, *, width: int, max_lines: int) -> list[str]:
    """Lines of at most `width` characters, broken between words; text beyond `max_lines` is
    cut and the last line ends with "…"."""
    lines = textwrap.wrap(text, width=width) or [""]
    if len(lines) <= max_lines:
        return lines
    last = lines[max_lines - 1]
    while len(last) + 1 > width and " " in last:
        last = last.rsplit(" ", 1)[0]
    return [*lines[: max_lines - 1], f"{last}…"]


def beat_seconds(audio_s: float, *, pause_s: float, frame_s: float) -> float:
    """How long a turn's frame stays on screen: its audio plus a pause, in whole video frames
    (so the audio padded to the same length stays in sync)."""
    frames = math.ceil(round((audio_s + pause_s) / frame_s, 6))
    return round(frames * frame_s, 3)


class Segment(BaseModel):
    """One stretch of the video: a conversation's title card, or a turn with its audio."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["title", "turn"]
    seconds: float
    audio: Path | None  # None: silence (title card)
    conversation: str  # the conversation's title
    name: str  # the conversation's name: its own clip, `clips/<name>.mp4` (TASK-070)
    heading: str  # the conversation title, or the speaker
    lines: list[str]  # what the conversation shows, or the wrapped caption
    panel: Panel | None
    label: str  # which conversation, e.g. "2 / 3"


def conversation_segments(
    beats: Sequence[Beat],
    durations: Mapping[Path, float],
    *,
    title: str,
    shows: Sequence[str],
    label: str,
    name: str,
) -> list[Segment]:
    """The title card, then each turn timed to its audio (`durations`: seconds per audio file,
    measured at the edge). Raises UnpairedAudioError for audio without a measured length."""
    segments = [
        Segment(
            kind="title",
            seconds=TITLE_SECONDS,
            audio=None,
            conversation=title,
            name=name,
            heading=title,
            lines=list(shows),
            panel=None,
            label=label,
        )
    ]
    for beat in beats:
        if beat.audio not in durations:
            raise UnpairedAudioError(f"no audio length for {beat.audio}")
        segments.append(
            Segment(
                kind="turn",
                seconds=beat_seconds(durations[beat.audio], pause_s=PAUSE_S, frame_s=FRAME_S),
                audio=beat.audio,
                conversation=title,
                name=name,
                heading=beat.speaker,
                lines=wrap_caption(beat.text, width=CAPTION_CHARS, max_lines=CAPTION_LINES),
                panel=beat.panel,
                label=label,
            )
        )
    return segments


class Video(BaseModel):
    """What `scripts/make_demo.py` draws: the poster's text and every segment in order."""

    model_config = ConfigDict(frozen=True)

    title: str
    contents: list[str]  # the conversation titles, for the poster
    stack: str
    segments: list[Segment]
