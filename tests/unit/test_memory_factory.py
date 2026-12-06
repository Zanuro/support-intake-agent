"""The composition root picks the memory adapter from settings (PRD 005): off by default (tests,
evals, the demo recorder and the scenario lane stay blank-slate), JSON files for the terminal,
Upstash Redis for the web; a hosted store without its URL, token or secret stops startup."""

import pytest
from pydantic import SecretStr

from intake_agent.channels import ScriptedChannel
from intake_agent.config import Settings
from intake_agent.factory import StartupError, make_memory, open_session_runner
from intake_agent.memory import MemorySettingsError
from intake_agent.memory.upstash import UpstashMemoryStore

COMPLETE = ["NG-123456", "The tent pole snapped the first time I set it up", "broken", "asap", "y"]


def offline(tmp_path, **overrides):
    return Settings(_env_file=None, use_fakes=True, data_dir=tmp_path / "records", **overrides)


async def two_conversations(settings):
    async with open_session_runner(settings) as runner:
        first = await runner.run(ScriptedChannel(COMPLETE))
    async with open_session_runner(settings) as runner:
        second = await runner.run(ScriptedChannel(["NG-123456"]))
    return first, second


async def test_memory_is_off_by_default(tmp_path):
    settings = offline(tmp_path)
    assert settings.memory == "off"

    _, second = await two_conversations(settings)

    assert second.recall is None


async def test_files_memory_recalls_the_earlier_conversation_and_stores_only_hashes(tmp_path):
    settings = offline(tmp_path, memory="files", memory_dir=tmp_path / "memory")

    first, second = await two_conversations(settings)

    assert second.recall is not None
    assert second.recall.contacts[0].conversation_id == first.conversation_id
    files = list((tmp_path / "memory").iterdir())
    assert files and all("NG-123456" not in f.read_text() and "123456" not in f.name for f in files)


def test_the_hosted_store_takes_the_upstash_or_vercel_variable_names():
    upstash = Settings.model_validate(
        {"UPSTASH_REDIS_REST_URL": "https://a.upstash.io", "UPSTASH_REDIS_REST_TOKEN": "t1"}
    )
    vercel = Settings.model_validate(
        {"KV_REST_API_URL": "https://b.upstash.io", "KV_REST_API_TOKEN": "t2"}
    )

    assert upstash.memory_rest_url == "https://a.upstash.io"
    assert upstash.memory_rest_token == SecretStr("t1")
    assert vercel.memory_rest_url == "https://b.upstash.io"
    assert vercel.memory_rest_token == SecretStr("t2")


def test_the_hosted_store_is_built_from_its_settings(tmp_path):
    settings = offline(
        tmp_path,
        memory="upstash",
        memory_rest_url="https://a.upstash.io",
        memory_rest_token="t1",
        memory_secret="s" * 32,
    )

    memory = make_memory(settings)

    assert memory is not None and isinstance(memory.store, UpstashMemoryStore)


@pytest.mark.parametrize(
    ("missing", "named"),
    [
        ("memory_rest_url", "UPSTASH_REDIS_REST_URL"),
        ("memory_rest_token", "UPSTASH_REDIS_REST_TOKEN"),
        ("memory_secret", "INTAKE_MEMORY_SECRET"),
    ],
)
def test_a_hosted_store_without_its_url_token_or_secret_stops_startup(tmp_path, missing, named):
    complete = {
        "memory_rest_url": "https://a.upstash.io",
        "memory_rest_token": "t1",
        "memory_secret": "s" * 32,
    }
    settings = offline(tmp_path, memory="upstash", **{**complete, missing: None})

    with pytest.raises(StartupError, match=named) as raised:
        make_memory(settings)

    assert isinstance(raised.value.cause, MemorySettingsError)
    assert "t1" not in str(raised.value)


def test_the_session_secret_is_the_hosted_stores_key_when_no_memory_secret_is_set(tmp_path):
    settings = offline(
        tmp_path,
        memory="upstash",
        memory_rest_url="https://a.upstash.io",
        memory_rest_token="t1",
        session_secret="x" * 32,
    )

    assert make_memory(settings) is not None


# --- Postgres (TASK-024): Neon via the Vercel integration -----------------------------------------


def test_the_postgres_store_takes_the_neon_integration_variable_names():
    neon = Settings.model_validate({"DATABASE_URL": "postgresql://u:p@neon.test/db"})
    vercel = Settings.model_validate({"POSTGRES_URL": "postgresql://u:p@vercel.test/db"})
    own = Settings.model_validate({"INTAKE_MEMORY_DATABASE_URL": "postgresql://u:p@own.test/db"})

    assert neon.memory_database_url == SecretStr("postgresql://u:p@neon.test/db")
    assert vercel.memory_database_url == SecretStr("postgresql://u:p@vercel.test/db")
    assert own.memory_database_url == SecretStr("postgresql://u:p@own.test/db")


def test_the_postgres_store_is_built_from_its_settings(tmp_path):
    from intake_agent.memory.postgres import PostgresMemoryStore

    settings = offline(
        tmp_path,
        memory="postgres",
        memory_database_url="postgresql://u:p@neon.test/db",
        memory_secret="s" * 32,
    )

    memory = make_memory(settings)

    assert memory is not None and isinstance(memory.store, PostgresMemoryStore)


@pytest.mark.parametrize(
    ("missing", "named"),
    [("memory_database_url", "DATABASE_URL"), ("memory_secret", "INTAKE_MEMORY_SECRET")],
)
def test_postgres_memory_without_its_url_or_secret_stops_startup(tmp_path, missing, named):
    complete = {"memory_database_url": "postgresql://u:pw-0000@neon.test/db", "memory_secret": "s"}
    settings = offline(tmp_path, memory="postgres", **{**complete, missing: None})

    with pytest.raises(StartupError, match=named) as raised:
        make_memory(settings)

    assert isinstance(raised.value.cause, MemorySettingsError)
    assert "pw-0000" not in str(raised.value)
