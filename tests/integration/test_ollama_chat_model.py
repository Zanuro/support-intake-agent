"""Real local LLM (ADR-B): the Ollama adapter against a running Ollama server.

Skips with a labelled reason when Ollama isn't reachable or a model isn't pulled. Asserts on
decisions (tool calls, accepted values, startup behaviour), never on reply wording.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime

import httpx
import pytest
from ollama import AsyncClient

from intake_agent.agent import IntakeAgent
from intake_agent.agent.replies import read_back
from intake_agent.agent.summariser import MAX_KEY_POINTS, Summariser
from intake_agent.config import Settings
from intake_agent.domain.intake_state import CloseReason, ConversationStatus, IntakeState
from intake_agent.domain.record import ChannelKind, ConversationRecord, Metadata, Speaker, Turn
from intake_agent.domain.ticket import Ticket, TicketDraft
from intake_agent.llm.ollama_adapter import OllamaChatModel

pytestmark = pytest.mark.integration

SETTINGS = Settings()


def _skip_reason() -> str | None:
    host, model = SETTINGS.ollama_host, SETTINGS.llm_model
    try:
        listing = httpx.get(f"{host}/api/tags", timeout=5).json()
    except httpx.HTTPError as exc:
        return f"local model runtime unavailable — Ollama not reachable at {host} ({exc})"
    pulled = {m["model"] for m in listing.get("models", [])}
    for needed in {model, SETTINGS.summary_model}:
        if needed not in pulled:
            return f"local model runtime unavailable — {needed} not pulled (ollama pull {needed})"
    return None


@pytest.fixture(scope="module")
def ollama_ready():
    """Probed when a test runs, not at import: collecting tests never touches the network."""
    reason = _skip_reason()
    if reason is not None:
        pytest.skip(reason)


@pytest.mark.usefixtures("ollama_ready")
async def test_order_number_round_trips_through_a_real_tool_call():
    async with AsyncClient(host=SETTINGS.ollama_host, timeout=SETTINGS.llm_timeout_s) as client:
        model = OllamaChatModel(client, SETTINGS.llm_model)
        await model.check_ready()
        outcome = await IntakeAgent(model).respond(
            IntakeState().begin_turn("Hi, my order is NG-123456.")
        )

    assert outcome.draft.order_number == "NG-123456"  # proposed via update_ticket, then validated
    assert outcome.reply.strip()
    assert outcome.problems == []


@pytest.mark.usefixtures("ollama_ready")
def test_model_not_pulled_stops_the_app_with_the_pull_command(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "intake_agent"],
        input="",
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "INTAKE_USE_FAKES": "false",
            "INTAKE_OLLAMA_HOST": SETTINGS.ollama_host,
            "INTAKE_LLM_MODEL": "no-such-model:0b",
            "INTAKE_DATA_DIR": str(tmp_path / "out"),
        },
        timeout=60,
    )

    assert result.returncode == 2
    assert "ollama pull no-such-model:0b" in result.stderr
    assert "Traceback" not in result.stderr


def _closed_conversation() -> ConversationRecord:
    """A complete conversation as the runner stores it, about to be summarised."""
    at = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    draft = TicketDraft(
        order_number="NG-246810",
        description="The sleeping bag zipper arrived broken",
        category="damaged_item",
        urgency="high",
    )
    lines = [
        (Speaker.AGENT, "Hi, this is Nimbus Gear support. What's your order number?"),
        (Speaker.CUSTOMER, "Order NG-246810: the sleeping bag zipper arrived broken. High."),
        (Speaker.AGENT, read_back(draft)),
        (Speaker.CUSTOMER, "yes"),
        (Speaker.AGENT, "Thank you, your ticket is submitted. Your ticket number is TKT-7K4Q2M."),
    ]
    return ConversationRecord(
        conversation_id="integration",
        channel=ChannelKind.TEXT,
        status=ConversationStatus.COMPLETE,
        close_reason=CloseReason.CONFIRMED,
        started_at=at,
        ticket=Ticket(ticket_id="TKT-7K4Q2M", **draft.model_dump()),
        draft=draft,
        missing_fields=[],
        turns=[Turn(index=i, role=role, text=text, at=at) for i, (role, text) in enumerate(lines)],
        metadata=Metadata(app_version="0", prompt_version="p", models={}, caps={}),
    )


@pytest.mark.usefixtures("ollama_ready")
async def test_real_summary_is_schema_valid_and_grounded_in_the_conversation():
    async with AsyncClient(host=SETTINGS.ollama_host, timeout=SETTINGS.llm_timeout_s) as client:
        model = OllamaChatModel(client, SETTINGS.summary_model)
        outcome = await Summariser(model, timeout_s=60).summarise(_closed_conversation())

    assert outcome.problem is None  # schema-valid and grounded: no fallback
    assert outcome.summary.generated_by == "llm"
    assert 1 <= len(outcome.summary.key_points) <= MAX_KEY_POINTS
    assert "NG-246810" in outcome.summary.model_dump_json()  # the real order number is kept


@pytest.mark.usefixtures("ollama_ready")
def test_summary_model_not_pulled_stops_the_app_with_the_pull_command(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "intake_agent"],
        input="",
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "INTAKE_USE_FAKES": "false",
            "INTAKE_OLLAMA_HOST": SETTINGS.ollama_host,
            "INTAKE_SUMMARY_MODEL": "no-such-summary-model:0b",
            "INTAKE_DATA_DIR": str(tmp_path / "out"),
        },
        timeout=60,
    )

    assert result.returncode == 2
    assert "ollama pull no-such-summary-model:0b" in result.stderr
    assert "Traceback" not in result.stderr
