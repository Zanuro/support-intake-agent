"""Composition root: the only place that reads settings and picks adapters."""

import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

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
