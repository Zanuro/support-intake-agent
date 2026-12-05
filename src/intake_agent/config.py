"""Settings from the environment (`INTAKE_` prefix) and an optional `.env` file."""

import tempfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# kokoro-onnx v1.0 release files: int8 is ~90 MB and twice as fast as full precision (~330 MB).
KokoroModelFile = Literal["kokoro-v1.0.int8.onnx", "kokoro-v1.0.fp16.onnx", "kokoro-v1.0.onnx"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTAKE_", env_file=".env", extra="ignore")

    use_fakes: bool = True  # false = the real local LLM served by Ollama
    # Log level on stderr. Warnings name only the failure kind; customer text is logged at DEBUG.
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    data_dir: Path = Path("data/conversations")
    # Where a conversation is saved when data_dir can't be written (PRD error matrix).
    fallback_data_dir: Path = Path(tempfile.gettempdir()) / "support-intake-agent" / "conversations"
    max_llm_calls_per_turn: int = 3
    ollama_host: str = "http://localhost:11434"
    llm_model: str = "qwen3:8b"
    llm_timeout_s: float = Field(default=60.0, gt=0)  # per model request
    llm_retry_delay_s: float = Field(default=1.0, ge=0)  # pause before the one retry of a call
    llm_keep_alive: str | None = None  # how long Ollama keeps the model loaded, e.g. "30m"
    summary_model: str = "qwen3:8b"  # end-of-conversation summary (JSON-schema output)
    # Short on purpose: closing (also on Ctrl-C) waits at most this long, then uses the fallback.
    summary_timeout_s: float = Field(default=15.0, gt=0)
    # Speech (ADR-C): local models, weights downloaded into speech_cache_dir on first use.
    speech_cache_dir: Path = Path.home() / ".cache" / "intake-agent"
    stt_model: str = "small"  # faster-whisper size: tiny | base | small | medium
    stt_device: str = "cpu"  # "mps" is ~4x faster on Apple Silicon (experimental in CTranslate2)
    stt_compute_type: str = "int8"
    # A transcript below this confidence is flagged low (the voice channel asks again).
    stt_min_confidence: float = Field(default=0.4, ge=0.0, le=1.0)
    tts_model: KokoroModelFile = "kokoro-v1.0.int8.onnx"
    tts_voice: str = "af_heart"  # Kokoro voice for English and any language without its own
    # Voice per reply language; env form "es=ef_dora,pt=pf_dora".
    tts_voices: Annotated[dict[str, str], NoDecode] = {"es": "ef_dora", "pt": "pf_dora"}

    # Voice channel (ADR-D). An input folder of WAV files replaces the microphone (demos, checks).
    voice_input_dir: Path | None = None
    voice_output_dir: Path | None = None  # with an input folder: write replies here, don't play
    voice_max_record_s: float = Field(default=30.0, gt=0)  # a recording stops by itself then
    # From this many unclear utterances in a row, the re-ask suggests typing instead.
    voice_misses_before_typing: int = Field(default=2, ge=1)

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
