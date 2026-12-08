"""Settings from the environment (`INTAKE_` prefix) and an optional `.env` file."""

import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# The repository root (src/intake_agent/config.py → ../..): read-only content shipped with the code,
# such as the knowledge base, is found from here whatever the working directory.
REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE_FOLDER = "knowledge_base"


def default_knowledge_dir(roots: Sequence[Path]) -> Path:
    """The knowledge base in the first root that has one, else where the first root would have it
    (so the startup error names that place). Roots: the repository (run from source), then the
    working directory (the Vercel function root, when the package is installed elsewhere)."""
    for root in roots:
        if (root / KNOWLEDGE_FOLDER).is_dir():
            return root / KNOWLEDGE_FOLDER
    return roots[0] / KNOWLEDGE_FOLDER


# kokoro-onnx v1.0 release files: int8 is ~90 MB and twice as fast as full precision (~330 MB).
KokoroModelFile = Literal["kokoro-v1.0.int8.onnx", "kokoro-v1.0.fp16.onnx", "kokoro-v1.0.onnx"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTAKE_", env_file=".env", extra="ignore")

    use_fakes: bool = True  # false = the real LLM (llm_provider: local Ollama by default)
    # Log level on stderr. Warnings name only the failure kind; customer text is logged at DEBUG.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    # Web (TASK-033): plain text lines, or one JSON object per line (Vercel). One summary line per
    # API request is always logged, whatever the level.
    log_format: Literal["text", "json"] = "text"
    data_dir: Path = Path("data/conversations")
    # Where a conversation is saved when data_dir can't be written (PRD error matrix).
    fallback_data_dir: Path = Path(tempfile.gettempdir()) / "support-intake-agent" / "conversations"
    max_llm_calls_per_turn: int = 3
    # Articles for search_knowledge_base (PRD 004).
    knowledge_dir: Path = Field(
        default_factory=lambda: default_knowledge_dir([REPO_ROOT, Path.cwd()])
    )
    # Which ChatModel adapter the factory builds (PRD 002 ADR-H): the local Ollama server, or any
    # OpenAI-compatible endpoint (Groq by default) for the hosted demo.
    llm_provider: Literal["ollama", "openai_compatible"] = "ollama"
    ollama_host: str = "http://localhost:11434"
    llm_base_url: str = "https://api.groq.com/openai/v1"  # openai_compatible only
    llm_api_key: SecretStr | None = None  # openai_compatible only; never logged or shown
    # openai_compatible only: "none" switches thinking off (qwen/qwen3.8-27b); empty = not sent
    # (gpt-oss models accept only low | medium | high).
    llm_reasoning_effort: str | None = "none"
    llm_model: str = "qwen3:8b"  # hosted: e.g. qwen/qwen3.8-27b
    # openai_compatible only (TASK-022): a second model, with its own quota, that takes a call
    # when the first is rate limited (e.g. openai/gpt-oss-20b); empty = no fallback. Its own
    # reasoning effort: gpt-oss models reject "none".
    llm_fallback_model: str | None = None
    llm_fallback_reasoning_effort: str | None = "low"
    llm_timeout_s: float = Field(default=60.0, gt=0)  # per model request
    llm_retry_delay_s: float = Field(default=1.0, ge=0)  # pause before the one retry of a call
    # A rate-limited call (HTTP 429) is retried after the server's Retry-After only up to this.
    llm_max_retry_wait_s: float = Field(default=10.0, ge=0)
    llm_keep_alive: str | None = None  # how long Ollama keeps the model loaded, e.g. "30m"
    # Ollama context window in tokens, sent with every request. Ollama's default (4096 on
    # qwen3:8b) silently drops the oldest messages: the longest web conversation (20 messages of
    # 1000 characters) needs about 10k tokens (TASK-051).
    ollama_num_ctx: int = Field(default=16384, ge=2048)
    summary_model: str = "qwen3:8b"  # end-of-conversation summary (JSON-schema output)
    # Short on purpose: closing (also on Ctrl-C) waits at most this long, then uses the fallback.
    summary_timeout_s: float = Field(default=15.0, gt=0)
    # Speech (ADR-C): local models, weights downloaded into speech_cache_dir on first use.
    speech_cache_dir: Path = Path.home() / ".cache" / "intake-agent"
    stt_model: str = "small"  # faster-whisper size: tiny | base | small | medium
    # "auto": the Apple GPU (mps) on Apple Silicon, cpu elsewhere; any failure on the GPU falls
    # back to cpu (TASK-032). Or "cpu" / "mps" by hand.
    stt_device: str = "auto"
    stt_compute_type: str = "int8"
    # A transcript below this confidence is flagged low (the voice channel asks again).
    stt_min_confidence: float = Field(default=0.4, ge=0.0, le=1.0)
    tts_model: KokoroModelFile = "kokoro-v1.0.int8.onnx"
    tts_voice: str = "af_heart"  # Kokoro voice for English and any language without its own
    # Voice per reply language; env form "es=ef_dora,pt=pf_dora".
    tts_voices: Annotated[dict[str, str], NoDecode] = {"es": "ef_dora", "pt": "pf_dora"}

    # Web demo (PRD 002): the HMAC key of the session token. Required unless use_fakes (offline
    # dev then gets a random one per process); generate with `openssl rand -hex 32`.
    session_secret: SecretStr | None = None
    # Speech-to-text for the web page's microphone, on the same OpenAI-compatible endpoint and key
    # as the hosted chat model (INTAKE_LLM_BASE_URL / INTAKE_LLM_API_KEY): Groq Whisper.
    stt_hosted_model: str = "whisper-large-v3-turbo"
    stt_timeout_s: float = Field(default=30.0, gt=0)
    # Per-client limits (TASK-033): conversation requests per minute, and conversation starts per
    # UTC day. Counted in this instance's memory, or (rate_limit_store=postgres) in the memory
    # database (memory_database_url) so every serverless instance shares them.
    web_requests_per_minute: int = Field(default=20, ge=1)
    web_starts_per_day: int = Field(default=20, ge=1)
    rate_limit_store: Literal["memory", "postgres"] = "memory"
    # HMAC key of the hashed client addresses; empty = session_secret.
    rate_limit_secret: SecretStr | None = None
    # A store slower than this fails open to the per-instance limit (logged at WARNING).
    rate_limit_timeout_s: float = Field(default=1.5, gt=0)
    # Optional bot protection on conversation starts (TASK-033): Cloudflare Turnstile. Both keys
    # set = on (the page renders the widget, /api/start verifies its token); both empty = off.
    turnstile_site_key: str | None = None
    turnstile_secret: SecretStr | None = None
    turnstile_timeout_s: float = Field(default=3.0, gt=0)  # slower = Turnstile down: fail open
    # Daily aggregate counters (TASK-033): off, or postgres (memory_database_url) for /api/stats.
    event_archive: Literal["off", "postgres"] = "off"
    archive_cron_secret: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("CRON_SECRET", "INTAKE_ARCHIVE_CRON_SECRET")
    )
    stats: Literal["off", "postgres"] = "off"
    # Optional error reporting (TASK-033): Sentry's own variable names; empty DSN = off.
    sentry_dsn: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("sentry_dsn", "INTAKE_SENTRY_DSN", "SENTRY_DSN"),
    )
    sentry_environment: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "sentry_environment", "INTAKE_SENTRY_ENVIRONMENT", "SENTRY_ENVIRONMENT", "VERCEL_ENV"
        ),
    )

    # Memory across sessions (PRD 005): off (default: tests, evals, scenarios start blank), files
    # (memory_dir; `make chat` / `make voice` pass it), postgres (Neon via Vercel: the web demo,
    # TASK-024) or upstash (Upstash Redis REST).
    memory: Literal["off", "files", "postgres", "upstash"] = "off"
    memory_dir: Path = Path("data/memory")
    # HMAC key of the hashed memory keys; empty = session_secret (required for upstash).
    memory_secret: SecretStr | None = None
    memory_ttl_days: int = Field(default=30, ge=1)  # a note is never recalled after this
    memory_keep: int = Field(default=5, ge=1)  # notes kept per order number / email
    # Per hosted-store request; a Neon free-tier database that slept wakes in about a second.
    memory_timeout_s: float = Field(default=5.0, gt=0)
    # Postgres: the Neon integration's variable (DATABASE_URL, pooled) or Vercel's POSTGRES_URL.
    memory_database_url: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "memory_database_url", "INTAKE_MEMORY_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL"
        ),
    )
    # Upstash's own variable names, or the ones the Vercel Upstash integration injects.
    memory_rest_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "memory_rest_url", "INTAKE_MEMORY_REST_URL", "UPSTASH_REDIS_REST_URL", "KV_REST_API_URL"
        ),
    )
    memory_rest_token: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "memory_rest_token",
            "INTAKE_MEMORY_REST_TOKEN",
            "UPSTASH_REDIS_REST_TOKEN",
            "KV_REST_API_TOKEN",
        ),
    )

    # Voice channel (ADR-D). An input folder of WAV files replaces the microphone (demos, checks).
    voice_input_dir: Path | None = None
    voice_output_dir: Path | None = None  # with an input folder: write replies here, don't play
    voice_max_record_s: float = Field(default=30.0, gt=0)  # a recording stops by itself then
    # From this many unclear utterances in a row, the re-ask suggests typing instead.
    voice_misses_before_typing: int = Field(default=2, ge=1)
    # Hands-free (TASK-032): listen after each reply; an end-of-speech detector stops the
    # recording after `voice_silence_s` of silence, or gives up after `voice_no_speech_s`.
    voice_headset: bool = False
    voice_mode: Literal["push_to_talk", "hands_free"] = "push_to_talk"
    voice_silence_s: float = Field(default=0.8, gt=0)
    voice_no_speech_s: float = Field(default=8.0, gt=0)

    @field_validator(
        "llm_reasoning_effort",
        "llm_fallback_model",
        "llm_fallback_reasoning_effort",
        "llm_api_key",
        "session_secret",
        "memory_secret",
        "rate_limit_secret",
        "turnstile_site_key",
        "turnstile_secret",
        "sentry_dsn",
        "sentry_environment",
        "memory_rest_url",
        "memory_rest_token",
        "memory_database_url",
        mode="before",
    )
    @classmethod
    def _empty_means_unset(cls, value: object) -> object:
        """`INTAKE_LLM_REASONING_EFFORT=` (empty) → None: the parameter is not sent at all."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("tts_voices", mode="before")
    @classmethod
    def _parse_voice_map(cls, value: object) -> object:
        """'es=ef_dora, pt=pf_dora' → {'es': 'ef_dora', 'pt': 'pf_dora'}."""
        if not isinstance(value, str):
            return value
        pairs = [item.split("=") for item in value.split(",") if item.strip()]
        if any(len(pair) != 2 for pair in pairs):
            raise ValueError("expected language=voice pairs, e.g. es=ef_dora,pt=pf_dora")
        return {language.strip(): voice.strip() for language, voice in pairs}
