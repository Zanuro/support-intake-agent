"""The published demo (public/demo/, served at /demo/) holds real stored records: each validates
against schema v1 and still shows what its conversation is meant to show; the page links each one
and the committed video stays small enough to serve from the repository."""

import re
from pathlib import Path

import pytest

from intake_agent.demo.page import POSTER, VIDEO
from intake_agent.demo.spec import DEMO_CONVERSATIONS, judge, load_demo
from intake_agent.domain.record import SCHEMA_VERSION, ConversationRecord

SITE = Path(__file__).parents[2] / "public" / "demo"
RECORDS = SITE / "records"
MAX_VIDEO_BYTES = 15_000_000  # nine conversations since TASK-070
MAX_CLIP_BYTES = 3_000_000  # one conversation
CONVERSATIONS = {c.name: c for c in load_demo(DEMO_CONVERSATIONS)}


def test_every_demo_conversation_has_its_record_and_nothing_else_is_published():
    assert sorted(p.stem for p in RECORDS.glob("*.json")) == sorted(CONVERSATIONS)


def stored(name: str) -> ConversationRecord:
    return ConversationRecord.model_validate_json(
        (RECORDS / f"{name}.json").read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("name", sorted(CONVERSATIONS))
def test_each_record_is_schema_v1_and_shows_what_its_conversation_is_meant_to(name):
    record = stored(name)
    returns_after = CONVERSATIONS[name].returns_after
    earlier = stored(returns_after) if returns_after else None  # the published earlier record

    # A human-review request is stored as schema 2 (it adds the review fields).
    review = record.close_reason == "human_review"
    assert record.schema_version == ("2" if review else SCHEMA_VERSION)
    assert record.channel == "voice" and record.summary is not None
    assert judge(record, CONVERSATIONS[name], earlier) == []
    if record.status != "complete":  # the failure and human-review paths submit nothing
        assert record.ticket is None
        return
    assert record.ticket is not None
    assert record.ticket.model_dump(exclude={"ticket_id"}) == record.draft.model_dump()
    assert record.metadata.models["chat"] == "qwen3:8b"  # recorded on the local stack


@pytest.mark.parametrize("name", sorted(CONVERSATIONS))
def test_records_name_only_fictional_contacts(name):
    text = (RECORDS / f"{name}.json").read_text(encoding="utf-8")

    emails = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)
    assert all(email.endswith("@example.com") for email in emails)


def test_the_page_links_every_record_the_video_and_the_live_chat():
    page = (SITE / "index.html").read_text(encoding="utf-8")

    assert all(f'href="records/{name}.json"' in page for name in CONVERSATIONS)
    assert all(f'src="clips/{name}.mp4"' in page for name in CONVERSATIONS)
    assert f'src="{VIDEO}"' in page and f'poster="{POSTER}"' in page
    assert '<a href="/">' in page


def test_the_committed_video_and_poster_exist_and_the_video_is_small():
    video = SITE / VIDEO

    assert (SITE / POSTER).stat().st_size > 0
    assert 0 < video.stat().st_size <= MAX_VIDEO_BYTES


@pytest.mark.parametrize("name", sorted(CONVERSATIONS))
def test_each_conversation_has_its_own_small_clip(name):
    assert 0 < (SITE / "clips" / f"{name}.mp4").stat().st_size <= MAX_CLIP_BYTES


def test_the_live_walkthrough_is_committed_small_and_described_on_the_page():
    """TASK-029: a browser recording of the live site (1280x800), shown in the page's slot."""
    from intake_agent.demo.page import WALKTHROUGH

    page = (SITE / "index.html").read_text(encoding="utf-8")

    assert 0 < (SITE / WALKTHROUGH).stat().st_size <= MAX_VIDEO_BYTES
    assert f'<source src="{WALKTHROUGH}"' in page
    assert 'width="1280" height="800"' in page  # the recording's own size: no letterboxing
    assert "returning customer" in page.split('id="walkthrough"')[1].split("</section>")[0]


def test_the_deploy_ships_the_per_conversation_clips():
    """TASK-070: `.vercelignore` drops every MP4 but the demo's; the clips must be kept too."""
    ignore = (SITE.parents[1] / ".vercelignore").read_text(encoding="utf-8").splitlines()

    assert "!public/demo/clips/*.mp4" in ignore
