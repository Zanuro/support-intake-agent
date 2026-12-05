"""Composition root: the only place that reads settings and picks adapters."""

import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial

from ollama import AsyncClient

from intake_agent.agent import IntakeAgent, Summariser
from intake_agent.channels import Channel, TextChannel
from intake_agent.clock import SpeakableTicketIds, SystemClock, UuidIds
from intake_agent.config import Settings
from intake_agent.llm import (
    ChatModel,
    ChatModelError,
    FakeChatModel,
    StructuredChatModel,
)
from intake_agent.llm.ollama_adapter import OllamaChatModel
from intake_agent.session import SessionRunner
from intake_agent.speech import SpeechToText, TextToSpeech
from intake_agent.speech.fake import FakeSpeechToText, FakeTextToSpeech
from intake_agent.speech.kokoro_adapter import KokoroTextToSpeech, load_kokoro_model
from intake_agent.speech.whisper_adapter import FasterWhisperSpeechToText, load_whisper_model
from intake_agent.storage import JsonFileConversationRepository


class StartupError(Exception):
    """The configured models aren't ready; `cause` says why (the edge words the fix)."""

    def __init__(self, cause: ChatModelError) -> None:
        super().__init__(str(cause))
        self.cause = cause


@dataclass(frozen=True)
class Models:
    chat: ChatModel  # conversation turns (tool calling)
    summary: StructuredChatModel  # end-of-conversation summary (JSON-schema output)


@asynccontextmanager
async def open_models(settings: Settings) -> AsyncGenerator[Models]:
    """The configured models, checked to be ready; their HTTP client is closed on exit."""
    if settings.use_fakes:
        yield Models(chat=FakeChatModel(), summary=FakeChatModel())
        return
    async with AsyncClient(host=settings.ollama_host, timeout=settings.llm_timeout_s) as client:
        keep_alive = settings.llm_keep_alive
        chat = OllamaChatModel(client, settings.llm_model, keep_alive=keep_alive)
        summary = OllamaChatModel(client, settings.summary_model, keep_alive=keep_alive)
        try:
            await chat.check_ready()
            await summary.check_ready()
        except ChatModelError as exc:
            raise StartupError(exc) from exc
        yield Models(chat=chat, summary=summary)


@asynccontextmanager
async def open_session_runner(settings: Settings) -> AsyncGenerator[SessionRunner]:
    async with open_models(settings) as models:
        yield SessionRunner(
            agent=IntakeAgent(
                models.chat,
                max_llm_calls=settings.max_llm_calls_per_turn,
                retry_delay_s=settings.llm_retry_delay_s,
            ),
            repository=JsonFileConversationRepository(settings.data_dir),
            clock=SystemClock(),
            ids=UuidIds(),
            ticket_ids=SpeakableTicketIds(),
            summariser=Summariser(models.summary, timeout_s=settings.summary_timeout_s),
            fallback_repository=JsonFileConversationRepository(settings.fallback_data_dir),
        )


def make_text_channel() -> Channel:
    return TextChannel(sys.stdin, sys.stdout)


@dataclass(frozen=True)
class Speech:
    stt: SpeechToText
    tts: TextToSpeech


def make_speech(settings: Settings) -> Speech:
    """The configured speech adapters (ADR-C). The real ones load their models on first use (or
    `check_ready()`); their vendor libraries are imported only then."""
    if settings.use_fakes:
        return Speech(stt=FakeSpeechToText(), tts=FakeTextToSpeech())
    whisper_dir = settings.speech_cache_dir / "whisper"
    kokoro_dir = settings.speech_cache_dir / "kokoro"
    stt = FasterWhisperSpeechToText(
        partial(
            load_whisper_model,
            settings.stt_model,
            settings.stt_device,
            settings.stt_compute_type,
            whisper_dir,
        ),
        model=settings.stt_model,
        cache_dir=whisper_dir,
        min_confidence=settings.stt_min_confidence,
    )
    tts = KokoroTextToSpeech(
        partial(load_kokoro_model, settings.tts_model, kokoro_dir),
        model_file=settings.tts_model,
        cache_dir=kokoro_dir,
        default_voice=settings.tts_voice,
        voices_by_language=settings.tts_voices,
    )
    return Speech(stt=stt, tts=tts)
