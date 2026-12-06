"""Real hosted LLM (PRD 002 ADR-H): the OpenAI-compatible adapter against Groq (or whatever
INTAKE_LLM_BASE_URL points at).

Skips with a labelled reason when INTAKE_LLM_API_KEY is not set. Uses INTAKE_LLM_MODEL when
INTAKE_LLM_PROVIDER=openai_compatible, else the recommended hosted model, so the local Ollama
tests in the same run keep their own model. Asserts on decisions, never on reply wording.
"""

import httpx
import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import MAX_KEY_POINTS, Summariser
from intake_agent.clock import SystemClock
from intake_agent.config import Settings
from intake_agent.domain.intake_state import IntakeState
from intake_agent.llm import FakeChatModel, RateLimitedError
from intake_agent.llm.fallback import DailyCaps, FallbackChatModel
from intake_agent.llm.openai_compatible import OpenAICompatibleChatModel, provider_label
from tests.integration.records import closed_conversation

pytestmark = pytest.mark.integration

SETTINGS = Settings()
RECOMMENDED_HOSTED_MODEL = "qwen/qwen3.8-27b"
MODEL = (
    SETTINGS.llm_model if SETTINGS.llm_provider == "openai_compatible" else RECOMMENDED_HOSTED_MODEL
)


@pytest.fixture
async def hosted_model():
    """The adapter on the real endpoint, checked ready (bad key / unknown model fail loudly)."""
    if SETTINGS.llm_api_key is None:
        pytest.skip("hosted model key unavailable — INTAKE_LLM_API_KEY not set")
    async with httpx.AsyncClient(
        base_url=SETTINGS.llm_base_url, timeout=SETTINGS.llm_timeout_s
    ) as client:
        model = OpenAICompatibleChatModel(
            client,
            MODEL,
            api_key=SETTINGS.llm_api_key,
            reasoning_effort=SETTINGS.llm_reasoning_effort,
            provider=provider_label(SETTINGS.llm_base_url),
        )
        await model.check_ready()
        yield model


async def test_order_number_round_trips_through_a_real_hosted_tool_call(hosted_model):
    outcome = await IntakeAgent(hosted_model, retry_delay_s=2.0).respond(
        IntakeState().begin_turn("Hi, my order is NG-123456.")
    )

    assert outcome.draft.order_number == "NG-123456"  # proposed via update_ticket, then validated
    assert outcome.reply.strip()
    assert not outcome.model_failed, outcome.problems


async def test_real_hosted_summary_is_schema_valid_and_grounded(hosted_model):
    outcome = await Summariser(hosted_model, timeout_s=60).summarise(closed_conversation())

    assert outcome.problem is None  # schema-valid and grounded: no fallback
    assert outcome.summary.generated_by == "llm"
    assert 1 <= len(outcome.summary.key_points) <= MAX_KEY_POINTS
    assert "NG-246810" in outcome.summary.model_dump_json()  # the real order number is kept


RECOMMENDED_FALLBACK_MODEL = "openai/gpt-oss-20b"
FALLBACK_MODEL = SETTINGS.llm_fallback_model or RECOMMENDED_FALLBACK_MODEL


class CappedPrimary(FakeChatModel):
    """Stands in for the primary model on a day its quota has run out."""

    model_id = "fake:capped-primary"

    def __init__(self):
        daily_cap = RateLimitedError(
            "HTTP 429: Rate limit reached on tokens per day (TPD): Limit 200000, Used 199886",
            retry_after_s=690,
        )
        super().__init__([daily_cap])


async def test_a_capped_primary_falls_back_to_the_real_fallback_model():
    """TASK-022: one turn whose primary is over its daily cap is answered by the real fallback
    model (gpt-oss-20b by default), and the turn notes which model answered."""
    if SETTINGS.llm_api_key is None:
        pytest.skip("hosted model key unavailable — INTAKE_LLM_API_KEY not set")
    async with httpx.AsyncClient(
        base_url=SETTINGS.llm_base_url, timeout=SETTINGS.llm_timeout_s
    ) as client:
        fallback = OpenAICompatibleChatModel(
            client,
            FALLBACK_MODEL,
            api_key=SETTINGS.llm_api_key,
            reasoning_effort=SETTINGS.llm_fallback_reasoning_effort,
            provider=provider_label(SETTINGS.llm_base_url),
        )
        chain = FallbackChatModel([CappedPrimary(), fallback], DailyCaps(SystemClock()))

        outcome = await IntakeAgent(chain, retry_delay_s=2.0).respond(
            IntakeState().begin_turn("Hi, my order is NG-123456.")
        )

    assert outcome.draft.order_number == "NG-123456"
    assert outcome.reply.strip() and not outcome.model_failed and not outcome.model_busy
    notes = [p.message for p in outcome.problems if p.kind == "model_fallback"]
    assert notes == [
        f"answered by {fallback.model_id} (fake:capped-primary rate limited: daily cap)"
    ]
