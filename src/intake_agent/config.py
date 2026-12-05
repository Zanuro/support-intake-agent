"""Settings from the environment (`INTAKE_` prefix) and an optional `.env` file."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTAKE_", env_file=".env", extra="ignore")

    use_fakes: bool = True  # the real local LLM adapter arrives in TASK-003
    data_dir: Path = Path("data/conversations")
    max_llm_calls_per_turn: int = 3
