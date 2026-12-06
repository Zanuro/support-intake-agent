"""The composition root's hosted models with a fallback model (TASK-022), against an in-process
`httpx.MockTransport` stand-in for the endpoint (no network)."""

import json

import httpx
import pytest
from pydantic import SecretStr

from intake_agent.config import Settings
from intake_agent.factory import StartupError, open_models
from intake_agent.llm import ChatMessage, Role

KEY = "gsk_factory_test_key_000"
PRIMARY = "qwen/qwen3.8-27b"
BACKUP = "openai/gpt-oss-20b"
USER_HI = [ChatMessage(role=Role.USER, content="hi")]
DAILY_CAP = {
    "error": {
        "message": "Rate limit reached for model `qwen/qwen3.8-27b` in organization "
        "`org_01fakefakefake` service tier `on_demand` on tokens per day (TPD): Limit 200000, "
        "Used 199886, Requested 1748. Please try again in 11m30.3s.",
        "type": "tokens",
        "code": "rate_limit_exceeded",
    }
}


def hosted_settings(**overrides):
    settings = Settings(
        _env_file=None,
        use_fakes=False,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.test/openai/v1",
        llm_model=PRIMARY,
        summary_model=PRIMARY,
        llm_api_key=SecretStr(KEY),
        llm_reasoning_effort="none",
        llm_fallback_model=BACKUP,
    )
    return settings.model_copy(update=overrides)


class Endpoint:
    """Lists `served`; answers the models in `capped` with a daily-cap 429, the others with a
    text reply naming the model. Keeps every request."""

    def __init__(self, served=(PRIMARY, BACKUP), capped=()):
        self.served = served
        self.capped = capped
        self.requests: list[httpx.Request] = []

    def handle(self, request):
        self.requests.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in self.served]})
        model = json.loads(request.content)["model"]
        if model in self.capped:
            return httpx.Response(429, json=DAILY_CAP, headers={"retry-after": "690"})
        message = {"role": "assistant", "content": f"answered by {model}"}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    def bodies(self):
        return [json.loads(r.content) for r in self.requests if r.content]

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)


def test_the_fallback_settings_default_to_off_and_low_effort():
    settings = Settings(_env_file=None)

    assert settings.llm_fallback_model is None
    assert settings.llm_fallback_reasoning_effort == "low"  # gpt-oss rejects "none"


def test_an_empty_fallback_model_setting_means_off():
    assert Settings(_env_file=None, llm_fallback_model=" ").llm_fallback_model is None


async def test_a_capped_primary_hands_chat_and_summary_to_the_fallback_with_its_own_effort():
    endpoint = Endpoint(capped=(PRIMARY,))

    async with open_models(hosted_settings(), transport=endpoint.transport) as models:
        turn = await models.chat.complete(USER_HI, [])
        summary = await models.summary.complete_json(USER_HI, {"type": "object"})

    assert turn.text == f"answered by {BACKUP}"
    assert turn.fallback is not None and turn.fallback.model_id == f"openai_compatible:{BACKUP}"
    assert summary.text == f"answered by {BACKUP}" and summary.fallback is not None
    # The summary shares the chat model's chain: the cap is remembered, the primary not re-asked.
    sent = [(b["model"], b.get("reasoning_effort")) for b in endpoint.bodies()]
    assert sent == [(PRIMARY, "none"), (BACKUP, "low"), (BACKUP, "low")]
    assert all(r.headers["Authorization"] == f"Bearer {KEY}" for r in endpoint.requests)
    assert models.chat.model_id == f"openai_compatible:{PRIMARY}"  # the record names the primary


async def test_a_different_summary_model_gets_its_own_chain_with_the_same_fallback():
    endpoint = Endpoint(served=(PRIMARY, BACKUP, "other/summary"), capped=("other/summary",))

    async with open_models(
        hosted_settings(summary_model="other/summary"), transport=endpoint.transport
    ) as models:
        summary = await models.summary.complete_json(USER_HI, {"type": "object"})
        turn = await models.chat.complete(USER_HI, [])

    assert summary.text == f"answered by {BACKUP}"
    assert turn.text == f"answered by {PRIMARY}" and turn.fallback is None


async def test_the_startup_check_covers_the_fallback_model_and_names_its_setting():
    endpoint = Endpoint(served=(PRIMARY,))

    with pytest.raises(StartupError) as raised:
        async with open_models(hosted_settings(), transport=endpoint.transport):
            pass

    assert BACKUP in str(raised.value) and "INTAKE_LLM_FALLBACK_MODEL" in str(raised.value)
    assert KEY not in str(raised.value)


async def test_without_a_fallback_model_a_rate_limit_is_raised_as_before():
    endpoint = Endpoint(capped=(PRIMARY,))

    async with open_models(
        hosted_settings(llm_fallback_model=None), transport=endpoint.transport, check_ready=False
    ) as models:
        with pytest.raises(Exception, match="rate limiting") as raised:
            await models.chat.complete(USER_HI, [])

    assert raised.type.__name__ == "RateLimitedError"
    assert [b["model"] for b in endpoint.bodies()] == [PRIMARY]
