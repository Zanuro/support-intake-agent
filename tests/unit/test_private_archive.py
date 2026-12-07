import json
from pathlib import Path

from intake_agent.domain.record import ConversationRecord
from intake_agent.storage.archive import private_record


def test_archive_keeps_every_turn_and_only_controlled_ticket_information():
    sample = Path("public/demo/records/happy_path.json")
    source = ConversationRecord.model_validate_json(sample.read_bytes())
    marker = "Avery Smith, 32 Maple Road, +1 555 0100, avery@example.com"
    source.turns[1].text = source.turns[1].language = marker
    source.field_events[0].proposed = marker
    source.metadata.models["private"] = marker
    source.draft = source.draft.model_copy(update={"description": marker})
    assert source.ticket and source.summary
    source.summary = source.summary.model_copy(update={"summary": marker})
    source.ticket = source.ticket.model_copy(update={"description": marker})
    doc = private_record(source)
    raw = doc.model_dump_json()
    assert marker not in raw and source.conversation_id not in raw
    for value in (source.ticket.order_number, source.ticket.ticket_id, source.ticket.contact_email):
        assert value and value not in raw
    assert [turn.index for turn in doc.turns] == [turn.index for turn in source.turns]
    assert [turn.role for turn in doc.turns] == [turn.role for turn in source.turns]
    assert doc.turns[1].language is None
    assert doc.category == "damaged_item" and doc.urgency == "high"
    assert len(doc.field_events) == len(source.field_events)
    assert set(json.loads(raw)) == {
        "schema_version",
        "channel",
        "status",
        "close_reason",
        "category",
        "urgency",
        "turns",
        "field_events",
        "missing_fields",
        "error_stages",
        "summarised",
        "linked",
    }


def test_corrected_categories_can_be_audited_without_the_proposed_text():
    source = ConversationRecord.model_validate_json(
        Path("public/demo/records/messy_correction.json").read_bytes()
    )
    kinds = [e.category for e in private_record(source).field_events if e.category]
    assert kinds[0] == "wrong_item" and kinds[-1] == "damaged_item"
