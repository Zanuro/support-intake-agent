"""The committed sample records (docs/samples/, linked from the README) are real stored
records: they validate against the record model and hold values a reviewer can trust. Fictional
people only."""

import re
from pathlib import Path

import pytest

from intake_agent.domain.record import ConversationRecord

SAMPLES = Path(__file__).parents[2] / "docs" / "samples"


def samples() -> dict[str, ConversationRecord]:
    return {
        path.stem: ConversationRecord.model_validate_json(path.read_text(encoding="utf-8"))
        for path in sorted(SAMPLES.glob("*.json"))
    }


def test_the_samples_cover_a_complete_an_incomplete_a_corrected_and_a_voice_conversation():
    records = samples()

    assert {"complete", "incomplete"} <= {r.status for r in records.values()}
    assert any("correction" in name for name in records)
    assert any(r.channel == "voice" for r in records.values())


@pytest.mark.parametrize("name", sorted(samples()))
def test_each_sample_holds_sensible_values_for_its_outcome(name):
    record = samples()[name]

    assert record.summary is not None and record.ended_at is not None
    assert record.missing_fields == [
        f for f in record.missing_fields if record.draft.model_dump()[f] is None
    ]
    if record.status == "complete":
        assert record.ticket is not None and record.missing_fields == []
        assert record.ticket.model_dump(exclude={"ticket_id"}) == record.draft.model_dump()
    else:
        assert record.ticket is None and record.missing_fields


@pytest.mark.parametrize("name", sorted(samples()))
def test_samples_name_only_fictional_contacts(name):
    text = (SAMPLES / f"{name}.json").read_text(encoding="utf-8")

    emails = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)
    assert all(email.endswith("@example.com") for email in emails)
