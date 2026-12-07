"""The multi-turn suite (TASK-030): long conversations (8+ customer turns) with out-of-order
answers, corrections of corrections, a restated value, a digression and edits after the read-back,
judged on the stored record: final field accuracy, corrections applied, accepted fields asked
again, turns to completion and urgency corrections saved by code."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from intake_agent.config import Settings
from intake_agent.domain.fields import FieldName
from intake_agent.domain.record import (
    ChannelKind,
    ConversationRecord,
    ErrorEntry,
    ErrorStage,
    FieldEvent,
    Metadata,
    Speaker,
    Turn,
)
from intake_agent.domain.ticket import TicketDraft
from intake_agent.evals.datasets import DatasetError, MultiturnDataset, load_dataset
from intake_agent.evals.multiturn import (
    judge_multiturn,
    multiturn_metrics,
    reasked,
    run_multiturn,
)

AT = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
DATASETS = Path(__file__).parents[2] / "evals" / "datasets"
LINES = [f"line {i}" for i in range(8)]


def case(**expected):
    data = load_dataset(DATASETS / "multiturn.json", MultiturnDataset)
    first = data.scenarios[0].model_dump(mode="json")
    first["expected"] = {"status": "complete", "close_reasons": ["confirmed"], **expected}
    first["contains"] = {"description": ["stove", "valve|gas"]}
    return MultiturnDataset.model_validate({"version": 1, "scenarios": [first]}).scenarios[0]


def record(turns, *, events=(), draft=None, status="complete", errors=()):
    return ConversationRecord(
        conversation_id="c-1",
        channel=ChannelKind.TEXT,
        status=status,
        close_reason="confirmed" if status == "complete" else "input_ended",
        started_at=AT,
        turns=[
            Turn(index=i, role=role, text=text, at=AT, language="en")
            for i, (role, text) in enumerate(turns)
        ],
        field_events=list(events),
        draft=draft or TicketDraft(),
        errors=list(errors),
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )


A, C = Speaker.AGENT, Speaker.CUSTOMER


def accepted(turn, field, value):
    return FieldEvent(turn=turn, field=field, proposed=value, accepted=True)


def test_an_accepted_field_asked_again_is_a_reask_but_the_read_back_and_a_first_ask_are_not():
    stored = record(
        [
            (A, "Hi! Could you tell me your order number?"),  # first ask: nothing accepted yet
            (C, "NG-482913"),
            (A, "Thanks. What's your order number again?"),  # re-ask
            (C, "I told you."),
            (A, "Let me read your ticket back. Order NG-482913. Is that right?"),  # read-back
            (C, "What email do you need?"),
            (A, "Which email address can we reach you at?"),  # email never accepted: no re-ask
        ],
        events=[accepted(1, FieldName.ORDER_NUMBER, "NG-482913")],
    )

    assert reasked(stored) == [(2, FieldName.ORDER_NUMBER)]


def test_spanish_and_portuguese_questions_count_and_a_refused_value_may_be_asked_again():
    stored = record(
        [
            (A, "Hola."),
            (C, "Mi pedido es NG-482913 y mi correo es ana@example.com."),
            (A, "Gracias. ¿Cuál es su número de pedido?"),  # re-ask (es)
            (C, "Mi correo es ana@example"),
            (A, "Obrigado. Qual é o seu e-mail?"),  # the email was refused after: allowed
        ],
        events=[
            accepted(1, FieldName.ORDER_NUMBER, "NG-482913"),
            accepted(1, FieldName.CONTACT_EMAIL, "ana@example.com"),
            FieldEvent(turn=3, field=FieldName.CONTACT_EMAIL, proposed="ana@x", accepted=False),
        ],
    )

    assert reasked(stored) == [(2, FieldName.ORDER_NUMBER)]


def test_the_verdict_counts_fields_corrections_turns_and_corrections_saved_by_code():
    draft = TicketDraft(
        order_number="NG-482913",
        category="damaged_item",
        urgency="high",
        description="The camping stove leaks gas at the valve.",
    )
    stored = record(
        [(A, "Hi")] + [(C, line) for line in LINES[:4]] + [(A, "Ticket created.")],
        events=[
            accepted(1, FieldName.ORDER_NUMBER, "NG-482931"),
            accepted(2, FieldName.ORDER_NUMBER, "NG-482913"),
            accepted(3, FieldName.URGENCY, "medium"),
            accepted(4, FieldName.URGENCY, "high"),
        ],
        draft=draft,
        errors=[
            ErrorEntry(at=AT, stage=ErrorStage.LLM, kind="correction_saved_by_code", message="m")
        ],
    )
    expected = case(
        fields={"order_number": "NG-482913", "category": "damaged_item", "urgency": "low"},
        corrected={"order_number": "NG-482931", "urgency": "medium"},
    )

    verdict = judge_multiturn(stored, expected)

    assert (verdict.fields_right, verdict.fields_total) == (2, 3)  # urgency high, not low
    assert (verdict.corrections_applied, verdict.corrections_total) == (1, 2)
    assert verdict.turns_to_complete == 4 and verdict.saved_by_code == 1
    assert verdict.contains_missing == []


def test_an_early_value_lost_from_the_description_is_named():
    stored = record(
        [(A, "Hi"), (C, "x")], draft=TicketDraft(description="It broke."), status="abandoned"
    )

    verdict = judge_multiturn(stored, case())

    assert verdict.contains_missing == ["description: stove", "description: valve|gas"]
    assert verdict.turns_to_complete is None


def test_metrics_pool_the_runs_per_language():
    draft = TicketDraft(order_number="NG-482913", description="stove gas")
    done = record(
        [(A, "Hi"), (C, "a"), (A, "¿Cuál es su número de pedido?"), (C, "b")],
        events=[accepted(1, FieldName.ORDER_NUMBER, "NG-482913")],
        draft=draft,
    )
    verdicts = [
        judge_multiturn(done, case(fields={"order_number": "NG-482913"})),
        judge_multiturn(done, case(fields={"order_number": "NG-111111"})),
    ]

    found = {m.key: m for m in multiturn_metrics(verdicts, suffix="es")}

    assert found["field_accuracy_es"].detail == "1/2"
    assert found["reasks_per_conversation_es"].value == 1.0
    assert found["turns_to_complete_es"].value == 2.0


def test_a_multiturn_case_needs_eight_customer_turns(tmp_path):
    path = tmp_path / "short.json"
    path.write_text(
        '{"version": 1, "scenarios": [{"name": "short", "about": "", "customer": ["hi"], '
        '"expected": {"status": "complete", "close_reasons": ["confirmed"]}}]}',
        encoding="utf-8",
    )

    with pytest.raises(DatasetError, match="8 customer turns"):
        load_dataset(path, MultiturnDataset)


def test_the_committed_cases_cover_the_brief_in_three_languages():
    scenarios = load_dataset(DATASETS / "multiturn.json", MultiturnDataset).scenarios

    assert len(scenarios) >= 8
    languages = [s.expected.language or "en" for s in scenarios]
    assert languages.count("es") >= 2 and languages.count("pt") >= 2
    assert sum(bool(s.expected.corrected) for s in scenarios) >= 5


def offline(tmp_path):
    return Settings(use_fakes=True, data_dir=tmp_path / "unused", fallback_data_dir=tmp_path / "f")


async def test_the_cases_run_through_the_real_session_and_report_per_language(tmp_path):
    scenarios = load_dataset(DATASETS / "multiturn.json", MultiturnDataset).scenarios[:1]

    result = await run_multiturn(scenarios, offline(tmp_path), runs=1)

    assert result.suite == "multiturn" and result.status == "ran" and result.cases == 1
    keys = {m.key for m in result.metrics}
    assert {"field_accuracy", "correction_applied", "reasks_per_conversation"} <= keys
    assert {"turns_to_complete", "correction_saved_by_code"} <= keys
    assert result.tables[0].title == "Per scenario"
