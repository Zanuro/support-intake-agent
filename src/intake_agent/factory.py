"""Composition root: the only place that reads settings and picks adapters."""

import asyncio
import platform
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, TextIO

import httpx
from ollama import AsyncClient
from pydantic import SecretStr

from intake_agent.agent import IntakeAgent, Summariser
from intake_agent.audio import AudioError, AudioIO
from intake_agent.audio.sounddevice_adapter import SoundDeviceAudio, load_sounddevice
from intake_agent.audio.vad import VadSettings
from intake_agent.audio.wav_files import WavFileAudio
from intake_agent.channels import Channel, TextChannel
from intake_agent.channels.text import read_line
from intake_agent.channels.voice import VoiceChannel, VoiceOptions, press_enter
from intake_agent.clock import Clock, SpeakableTicketIds, SystemClock, UuidIds
from intake_agent.config import Settings
from intake_agent.knowledge import (
    BM25KnowledgeBase,
    KnowledgeBase,
    KnowledgeBaseError,
    load_articles,
)
from intake_agent.llm import (
    ChatModel,
    ChatModelError,
    FakeChatModel,
    StructuredChatModel,
)
from intake_agent.llm.fallback import DailyCaps, FallbackChatModel
from intake_agent.llm.ollama_adapter import OllamaChatModel
from intake_agent.llm.openai_compatible import OpenAICompatibleChatModel, provider_label
from intake_agent.memory import CustomerMemory, MemorySettingsError, MemoryStore, Retention
from intake_agent.memory.json_files import JsonFileMemoryStore
from intake_agent.memory.postgres import PostgresMemoryStore
from intake_agent.memory.upstash import UpstashMemoryStore
from intake_agent.session import SessionRunner
from intake_agent.speech import SpeechError, SpeechToText, TextToSpeech
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech
from intake_agent.storage import ConversationRepository, JsonFileConversationRepository
from intake_agent.warm_up import warm_up_chat, warm_up_speech

if TYPE_CHECKING:  # the `local` extra: imported for real only when used
    from intake_agent.speech.whisper_adapter import FasterWhisperSpeechToText


class StartupError(Exception):
    """The configured models or audio devices aren't ready; `cause` says why (the edge words the
    fix)."""

    def __init__(
        self,
        cause: ChatModelError | SpeechError | AudioError | KnowledgeBaseError | MemorySettingsError,
    ) -> None:
        super().__init__(str(cause))
        self.cause = cause


@dataclass(frozen=True)
class Models:
    chat: ChatModel  # conversation turns (tool calling)
    summary: StructuredChatModel  # end-of-conversation summary (JSON-schema output)


@asynccontextmanager
async def open_models(
    settings: Settings,
    *,
    check_ready: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
    caps: DailyCaps | None = None,
) -> AsyncGenerator[Models]:
    """The configured models, checked to be ready unless `check_ready=False` (the web API checks
    once in /api/health, not on every turn); their HTTP client is closed on exit. `transport`
    replaces the hosted endpoint's network (tests). `caps`: which hosted models are over their
    daily quota, shared by the callers that pass the same one (the web demo: every request of a
    process); a fresh one otherwise."""
    if settings.use_fakes:
        yield Models(chat=FakeChatModel(), summary=FakeChatModel())
        return
    if settings.llm_provider == "openai_compatible":
        caps = caps if caps is not None else DailyCaps(SystemClock())
        async with _open_hosted_models(settings, check_ready, transport, caps) as models:
            yield models
        return
    async with AsyncClient(host=settings.ollama_host, timeout=settings.llm_timeout_s) as client:
        keep_alive = settings.llm_keep_alive
        chat = OllamaChatModel(
            client, settings.llm_model, keep_alive=keep_alive, num_ctx=settings.ollama_num_ctx
        )
        summary = OllamaChatModel(
            client, settings.summary_model, keep_alive=keep_alive, num_ctx=settings.ollama_num_ctx
        )
        if check_ready:
            await _check_ready(chat, summary)
        yield Models(chat=chat, summary=summary)


@asynccontextmanager
async def _open_hosted_models(
    settings: Settings,
    check_ready: bool,
    transport: httpx.AsyncBaseTransport | None,
    caps: DailyCaps,
) -> AsyncGenerator[Models]:
    """Chat and summary through one OpenAI-compatible endpoint (PRD 002 ADR-H). With a fallback
    model (TASK-022) each goes through a chain: its own model first, then the fallback; one
    adapter per model, all on the same client and key."""
    async with httpx.AsyncClient(
        base_url=settings.llm_base_url, timeout=settings.llm_timeout_s, transport=transport
    ) as client:
        adapters = {
            model: _hosted_adapter(client, settings, model)
            for model in (settings.llm_model, settings.summary_model, settings.llm_fallback_model)
            if model is not None
        }
        if check_ready:
            await _check_ready(*adapters.values())
        chat = _with_fallback(adapters[settings.llm_model], settings, adapters, caps)
        summary = (
            chat
            if settings.summary_model == settings.llm_model
            else _with_fallback(adapters[settings.summary_model], settings, adapters, caps)
        )
        yield Models(chat=chat, summary=summary)


def _hosted_adapter(
    client: httpx.AsyncClient, settings: Settings, model: str
) -> OpenAICompatibleChatModel:
    """The adapter for one hosted model, with that model's reasoning effort (gpt-oss rejects the
    primary's "none") and the setting that names it, for the startup message."""
    if model == settings.llm_fallback_model:
        effort, setting = settings.llm_fallback_reasoning_effort, "INTAKE_LLM_FALLBACK_MODEL"
    elif model == settings.llm_model:
        effort, setting = settings.llm_reasoning_effort, "INTAKE_LLM_MODEL"
    else:
        effort, setting = settings.llm_reasoning_effort, "INTAKE_SUMMARY_MODEL"
    return OpenAICompatibleChatModel(
        client,
        model,
        api_key=settings.llm_api_key,
        reasoning_effort=effort,
        provider=provider_label(settings.llm_base_url),
        model_setting=setting,
    )


def _with_fallback(
    model: OpenAICompatibleChatModel,
    settings: Settings,
    adapters: dict[str, OpenAICompatibleChatModel],
    caps: DailyCaps,
) -> OpenAICompatibleChatModel | FallbackChatModel:
    """`model` alone when no (other) fallback model is set, else the chain model → fallback."""
    backup = settings.llm_fallback_model
    if backup is None or adapters[backup] is model:
        return model
    return FallbackChatModel([model, adapters[backup]], caps)


async def _check_ready(*models: OllamaChatModel | OpenAICompatibleChatModel) -> None:
    try:
        for model in models:
            await model.check_ready()
    except ChatModelError as exc:
        raise StartupError(exc) from exc


def load_knowledge_base(settings: Settings) -> BM25KnowledgeBase:
    """The provided knowledge base, indexed (milliseconds for ~15 articles). The same local index
    runs with Fakes, so offline `make chat` answers from the real articles. A broken folder or
    article stops startup (PRD 004)."""
    try:
        return BM25KnowledgeBase(load_articles(settings.knowledge_dir))
    except KnowledgeBaseError as exc:
        raise StartupError(exc) from exc


# Local files only: the terminal's records hold the raw values anyway (data/conversations/).
LOCAL_MEMORY_SECRET = "intake-agent-local-memory"
NO_MEMORY_URL = (
    "INTAKE_MEMORY=upstash needs the store's REST URL. Fix: set UPSTASH_REDIS_REST_URL (or "
    "KV_REST_API_URL, which the Vercel Upstash integration sets)."
)
NO_MEMORY_TOKEN = (
    "INTAKE_MEMORY=upstash needs the store's REST token. Fix: set UPSTASH_REDIS_REST_TOKEN (or "
    "KV_REST_API_TOKEN)."
)
NO_MEMORY_DATABASE = (
    "INTAKE_MEMORY=postgres needs the database URL. Fix: set DATABASE_URL (the Vercel Neon "
    "integration sets it; or POSTGRES_URL / INTAKE_MEMORY_DATABASE_URL)."
)


def no_memory_secret(memory: str) -> str:
    return (
        f"INTAKE_MEMORY={memory} needs a key to hash order numbers and emails. Fix: set "
        "INTAKE_MEMORY_SECRET (or INTAKE_SESSION_SECRET) to `openssl rand -hex 32`."
    )


def make_memory(
    settings: Settings,
    clock: Clock | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> CustomerMemory | None:
    """Memory across sessions as configured (PRD 005); None when off. A hosted store without its
    URL, token or secret stops startup. `transport` replaces the hosted store's network (tests)."""
    if settings.memory == "off":
        return None
    retention = Retention(
        keep=settings.memory_keep, max_age=timedelta(days=settings.memory_ttl_days)
    )
    secret = settings.memory_secret or settings.session_secret
    store: MemoryStore
    if settings.memory == "files":
        store = JsonFileMemoryStore(settings.memory_dir, retention)
        secret = secret or SecretStr(LOCAL_MEMORY_SECRET)
    elif settings.memory == "postgres":
        store, secret = _postgres_memory_store(settings, secret, retention)
    else:
        store, secret = _hosted_memory_store(settings, secret, retention, transport)
    return CustomerMemory(store, secret=secret, clock=clock or SystemClock(), retention=retention)


def _hosted_memory_store(
    settings: Settings,
    secret: SecretStr | None,
    retention: Retention,
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[UpstashMemoryStore, SecretStr]:
    """The Upstash store and its key secret; a missing URL, token or secret stops startup."""
    url, token = settings.memory_rest_url, settings.memory_rest_token
    if url is None or token is None or secret is None:
        needed = (
            (NO_MEMORY_URL, url),
            (NO_MEMORY_TOKEN, token),
            (no_memory_secret("upstash"), secret),
        )
        missing = [problem for problem, value in needed if value is None]
        raise StartupError(MemorySettingsError(" ".join(missing)))
    store = UpstashMemoryStore(
        url, token, retention=retention, timeout_s=settings.memory_timeout_s, transport=transport
    )
    return store, secret


def _postgres_memory_store(
    settings: Settings, secret: SecretStr | None, retention: Retention
) -> tuple[PostgresMemoryStore, SecretStr]:
    """The Postgres store and its key secret; a missing URL or secret stops startup."""
    url = settings.memory_database_url
    if url is None or secret is None:
        needed = ((NO_MEMORY_DATABASE, url), (no_memory_secret("postgres"), secret))
        missing = [problem for problem, value in needed if value is None]
        raise StartupError(MemorySettingsError(" ".join(missing)))
    store = PostgresMemoryStore(url, retention=retention, timeout_s=settings.memory_timeout_s)
    return store, secret


@asynccontextmanager
async def open_session_runner(
    settings: Settings, *, warm_up: bool = False
) -> AsyncGenerator[SessionRunner]:
    """`warm_up`: send the chat model one tiny request first (voice, TASK-032)."""
    # Before the models: a local problem fails fast. Reading the files runs off the event loop.
    knowledge = await asyncio.to_thread(load_knowledge_base, settings)
    memory = make_memory(settings)
    async with open_models(settings) as models:
        if warm_up:
            await warm_up_chat(models.chat)
        yield make_session_runner(
            settings,
            models,
            knowledge=knowledge,
            repository=JsonFileConversationRepository(settings.data_dir),
            fallback_repository=JsonFileConversationRepository(settings.fallback_data_dir),
            memory=memory,
        )


def make_session_runner(
    settings: Settings,
    models: Models,
    repository: ConversationRepository,
    fallback_repository: ConversationRepository | None = None,
    *,
    knowledge: KnowledgeBase,
    memory: CustomerMemory | None = None,
) -> SessionRunner:
    """A runner on the given models, stores and knowledge base (the terminal: JSON files; the
    web: memory); `memory` remembers returning customers (PRD 005, None = off)."""
    return SessionRunner(
        agent=IntakeAgent(
            models.chat,
            max_llm_calls=settings.max_llm_calls_per_turn,
            retry_delay_s=settings.llm_retry_delay_s,
            max_retry_wait_s=settings.llm_max_retry_wait_s,
            knowledge=knowledge,
        ),
        repository=repository,
        clock=SystemClock(),
        ids=UuidIds(),
        ticket_ids=SpeakableTicketIds(),
        summariser=Summariser(models.summary, timeout_s=settings.summary_timeout_s),
        fallback_repository=fallback_repository,
        memory=memory,
    )


def make_text_channel() -> Channel:
    return TextChannel(sys.stdin, sys.stdout)


@dataclass(frozen=True)
class Speech:
    stt: SpeechToText
    tts: TextToSpeech


def make_speech(settings: Settings) -> Speech:
    """The configured speech adapters (ADR-C). The real ones load their models on first use (or
    `check_ready()`); their vendor libraries are imported only then. Their modules need the
    `local` extra (numpy), so they are imported here, not at the top: the web demo, installed
    without it, imports this module too."""
    if settings.use_fakes:
        return Speech(stt=FakeSpeechToText(), tts=FakeTextToSpeech())
    from intake_agent.speech.kokoro_adapter import KokoroTextToSpeech, load_kokoro_model

    kokoro_dir = settings.speech_cache_dir / "kokoro"
    stt = local_speech_to_text(settings)
    tts = KokoroTextToSpeech(
        partial(load_kokoro_model, settings.tts_model, kokoro_dir),
        model_file=settings.tts_model,
        cache_dir=kokoro_dir,
        default_voice=settings.tts_voice,
        voices_by_language=settings.tts_voices,
    )
    return Speech(stt=stt, tts=tts)


def local_speech_to_text(settings: Settings) -> "FasterWhisperSpeechToText":
    """The local Whisper (`make voice`, and `make web` without a hosted key: TASK-065). Raises
    ImportError without the `local` extra; the model loads on first use."""
    from intake_agent.speech.whisper_adapter import FasterWhisperSpeechToText, load_whisper_model

    whisper_dir = settings.speech_cache_dir / "whisper"
    device = whisper_device(settings.stt_device)
    load = partial(
        load_whisper_model, settings.stt_model, device, settings.stt_compute_type, whisper_dir
    )
    on_cpu = partial(
        load_whisper_model, settings.stt_model, "cpu", settings.stt_compute_type, whisper_dir
    )
    return FasterWhisperSpeechToText(
        load,
        model=settings.stt_model,
        cache_dir=whisper_dir,
        min_confidence=settings.stt_min_confidence,
        device=device,
        fallback_load=None if device == "cpu" else on_cpu,
    )


def whisper_device(setting: str, *, system: str | None = None, machine: str | None = None) -> str:
    """The device Whisper loads on: `auto` is the Apple GPU (`mps`, CTranslate2's Metal backend)
    on Apple Silicon and the cpu elsewhere; anything else is used as given. Any other device than
    the cpu gets the cpu as fallback (see `FasterWhisperSpeechToText`)."""
    if setting != "auto":
        return setting
    system = platform.system() if system is None else system
    machine = platform.machine() if machine is None else machine
    return "mps" if (system, machine) == ("Darwin", "arm64") else "cpu"


def make_audio(settings: Settings) -> AudioIO:
    """The microphone + speaker, or WAV files as the customer's voice (INTAKE_VOICE_INPUT_DIR)
    with replies played on the speaker or written to INTAKE_VOICE_OUTPUT_DIR. Nothing touches
    PortAudio until `check_ready()`."""
    if settings.voice_input_dir is None:
        return SoundDeviceAudio(load_sounddevice)
    if settings.voice_output_dir is not None:
        return WavFileAudio(settings.voice_input_dir, output_dir=settings.voice_output_dir)
    speaker = SoundDeviceAudio(load_sounddevice, need_input=False)
    return WavFileAudio(settings.voice_input_dir, speaker=speaker)


async def open_voice_channel(settings: Settings, output: TextIO | None = None) -> Channel:
    """The push-to-talk channel (ADR-D), its audio and speech models checked to be ready, so a
    missing microphone or model stops startup instead of the conversation. It prints to `output`
    (default: the terminal)."""
    audio = make_audio(settings)
    speech = make_speech(settings)
    try:
        await audio.check_ready()
        await speech.stt.check_ready()
        await speech.tts.check_ready()
        await warm_up_speech(speech.stt, speech.tts)  # the first turn isn't the slow one
    except (AudioError, SpeechError) as exc:
        raise StartupError(exc) from exc
    file_driven = settings.voice_input_dir is not None
    return VoiceChannel(
        stt=speech.stt,
        tts=speech.tts,
        audio=audio,
        read_line=press_enter if file_driven else partial(read_line, sys.stdin),
        output=output if output is not None else sys.stdout,
        options=voice_options(settings),
    )


def voice_options(settings: Settings) -> VoiceOptions:
    return VoiceOptions(
        max_record_s=settings.voice_max_record_s,
        misses_before_typing=settings.voice_misses_before_typing,
        barge_in=settings.voice_input_dir is None,  # Enter while it speaks: the keyboard is there
        partial_stt=settings.voice_input_dir is None,
        headset=settings.voice_headset and settings.voice_input_dir is None,
        hands_free=settings.voice_mode == "hands_free",
        vad=VadSettings(
            silence_s=settings.voice_silence_s,
            no_speech_s=settings.voice_no_speech_s,
            max_s=settings.voice_max_record_s,
        ),
    )
