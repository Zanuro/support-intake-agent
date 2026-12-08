"""`scripts/acceptance.py` (TASK-066): its plumbing against the offline app, and its checks
against the stored samples. The real run is against `make web` or the live demo."""

import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient

from intake_agent.config import Settings
from intake_agent.web.composition import app_from_settings

ROOT = Path(__file__).parents[2]
SPEC = importlib.util.spec_from_file_location("acceptance", ROOT / "scripts" / "acceptance.py")
assert SPEC is not None and SPEC.loader is not None
acceptance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(acceptance)


def offline_api():
    app = app_from_settings(Settings(_env_file=None, use_fakes=True))
    return acceptance.Api(TestClient(app))


def sample(name):
    return json.loads((ROOT / "docs" / "samples" / f"{name}.json").read_text())


def test_a_typed_conversation_runs_to_a_stored_record_through_the_web_api():
    conversation = acceptance.Conversation(
        ["{order}", "The tent pole snapped on the first night", "broken", "asap", "yes"]
    )

    record = acceptance.run_conversation(offline_api(), conversation, {"order": "NG-123456"})

    assert (record["status"], record["close_reason"]) == ("complete", "confirmed")
    assert record["ticket"]["order_number"] == "NG-123456"


def test_a_conversation_left_open_is_ended_and_its_record_kept():
    conversation = acceptance.Conversation(["Hi, my boots arrived with a torn sole."])

    record = acceptance.run_conversation(offline_api(), conversation, {})

    assert record["status"] == "abandoned"
    assert "order_number" in record["missing_fields"]


def test_the_checks_pass_on_a_good_record_and_say_what_is_wrong_on_a_bad_one():
    record = sample("correction_after_read_back")
    ctx = {"order2": record["ticket"]["order_number"], "records": [record]}

    assert acceptance.status("complete", "confirmed")(record, ctx) is None
    assert acceptance.changed("urgency")(record, ctx) is None  # medium, then high
    assert "never changed" in acceptance.changed("order_number")(record, ctx)
    assert acceptance.ticket(order_number="{order2}")(record, ctx) is None
    assert acceptance.summary_with_key_points(record, ctx) is None
    assert "expected incomplete" in acceptance.status("incomplete")(record, ctx)
    assert "urgency" in acceptance.ticket(urgency="critical")(record, ctx)


def test_the_report_links_each_record_and_counts_the_passes(tmp_path):
    record = sample("complete_all_fields")
    case = acceptance.CASES[0]
    good = acceptance.Result(case, records=[record], checks=[("fields", None)])
    bad = acceptance.Result(case, records=[record], checks=[("urgency", "urgency 'low'")])

    text = acceptance.report([good, bad], "http://x", {"mode": "local"}, tmp_path)

    assert "**1 of 2 cases passed every check.**" in text
    assert f"[{case.name}.json]({case.name}.json)" in text
    assert "urgency: urgency 'low'" in text


ACCEPTANCE = ROOT / "docs" / "acceptance"


def committed_records():
    """Every record in the committed acceptance results (a memory case stores both of its
    conversations as a list)."""
    for path in sorted(ACCEPTANCE.glob("*/*.json")):
        body = json.loads(path.read_text(encoding="utf-8"))
        for number, record in enumerate(body if isinstance(body, list) else [body]):
            yield f"{path.parent.name}/{path.stem}#{number}", record


def test_the_committed_acceptance_records_are_real_stored_records_without_contact_details():
    from intake_agent.domain.record import ConversationRecord

    checked = 0
    for name, body in committed_records():
        record = ConversationRecord.model_validate(body)
        assert record.summary is not None and record.ended_at is not None, name
        assert record.draft.contact_email is None and record.draft.customer_name is None, name
        checked += 1
    assert checked == 0 or checked >= 17  # none committed yet, or a whole local run
