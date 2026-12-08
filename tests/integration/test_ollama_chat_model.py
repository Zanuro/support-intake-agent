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
from intake_agent.agent.intake_agent import _prompt
from intake_agent.agent.summariser import MAX_KEY_POINTS, Summariser
from intake_agent.agent.tools import registry
from intake_agent.config import Settings
from intake_agent.domain.intake_state import IntakeState
from intake_agent.domain.record import Speaker, Turn
from intake_agent.knowledge import NoKnowledge
from intake_agent.llm.ollama_adapter import OllamaChatModel, to_ollama_messages, to_ollama_tool
from tests.integration.records import closed_conversation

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


@pytest.mark.usefixtures("ollama_ready")
async def test_real_summary_is_schema_valid_and_grounded_in_the_conversation():
    async with AsyncClient(host=SETTINGS.ollama_host, timeout=SETTINGS.llm_timeout_s) as client:
        model = OllamaChatModel(client, SETTINGS.summary_model)
        outcome = await Summariser(model, timeout_s=60).summarise(closed_conversation())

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


def _longest_conversation_prompt() -> list:
    """The longest prompt a web conversation can send: 20 customer messages at the 1000-character
    limit (in Spanish, which needs more tokens per character than English), agent replies in
    between, the system prompt, the state brief and every tool."""
    now = datetime.now(UTC)
    customer = ("La mochila llegó con la cremallera rota y una correa descosida; " * 20)[:1000]
    agent = ("Lamento lo ocurrido con su mochila. ¿Me indica el número de pedido? " * 5)[:300]
    history = [
        Turn(
            index=i,
            role=Speaker.AGENT if i % 2 == 0 else Speaker.CUSTOMER,
            at=now,
            text=agent if i % 2 == 0 else customer,
        )
        for i in range(39)
    ]
    state = IntakeState(utterance=customer, heard=(customer,) * 20, customer_turns=20)
    return to_ollama_messages(_prompt(state, history, [], "es"))


@pytest.mark.usefixtures("ollama_ready")
async def test_the_longest_web_conversation_reaches_the_model_whole():
    """Ollama drops the oldest messages that don't fit its context without an error; with the
    configured size the model reads exactly as many prompt tokens as with a far larger one
    (TASK-051: at Ollama's default 4096 it read 4085 of 9974)."""
    tools = [to_ollama_tool(tool.spec) for tool in registry(NoKnowledge())]
    messages = _longest_conversation_prompt()
    async with AsyncClient(host=SETTINGS.ollama_host, timeout=SETTINGS.llm_timeout_s) as client:
        counts = [
            (
                await client.chat(
                    SETTINGS.llm_model,
                    messages,
                    tools=tools,
                    think=False,
                    options={"num_ctx": size, "num_predict": 1},
                )
            ).prompt_eval_count
            for size in (SETTINGS.ollama_num_ctx, 4 * SETTINGS.ollama_num_ctx)
        ]

    configured, unlimited = counts
    assert configured == unlimited < SETTINGS.ollama_num_ctx
