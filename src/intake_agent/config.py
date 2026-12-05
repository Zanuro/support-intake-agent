"""Settings from the environment (`INTAKE_` prefix) and an optional `.env` file."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTAKE_", env_file=".env", extra="ignore")

    use_fakes: bool = True  # false = the real local LLM served by Ollama
    data_dir: Path = Path("data/conversations")
    max_llm_calls_per_turn: int = 3
    ollama_host: str = "http://localhost:11434"
    llm_model: str = "qwen3:8b"
    llm_timeout_s: float = Field(default=60.0, gt=0)  # per model request
    llm_keep_alive: str | None = None  # how long Ollama keeps the model loaded, e.g. "30m"
    summary_model: str = "qwen3:8b"  # end-of-conversation summary (JSON-schema output)
    # Short on purpose: closing (also on Ctrl-C) waits at most this long, then uses the fallback.
    summary_timeout_s: float = Field(default=15.0, gt=0)
