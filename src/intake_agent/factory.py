"""Composition root: the only place that reads settings and picks adapters."""

import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from ollama import AsyncClient

from intake_agent.agent import IntakeAgent
from intake_agent.channels import Channel, TextChannel
from intake_agent.clock import SpeakableTicketIds, SystemClock, UuidIds
from intake_agent.config import Settings
from intake_agent.llm import ChatModel, ChatModelError, FakeChatModel
from intake_agent.llm.ollama_adapter import OllamaChatModel
from intake_agent.session import SessionRunner
from intake_agent.storage import JsonFileConversationRepository


class StartupError(Exception):
    """The app can't start with these settings; the message tells the user how to fix it."""


@asynccontextmanager
async def open_chat_model(settings: Settings) -> AsyncGenerator[ChatModel]:
    """The configured model, checked to be ready; its HTTP client is closed on exit."""
    if settings.use_fakes:
        yield FakeChatModel()
        return
    async with AsyncClient(host=settings.ollama_host, timeout=settings.llm_timeout_s) as client:
        model = OllamaChatModel(client, settings.llm_model, keep_alive=settings.llm_keep_alive)
        try:
            await model.check_ready()
        except ChatModelError as exc:
            raise StartupError(f"{exc} (INTAKE_OLLAMA_HOST={settings.ollama_host})") from exc
        yield model


@asynccontextmanager
async def open_session_runner(settings: Settings) -> AsyncGenerator[SessionRunner]:
    async with open_chat_model(settings) as model:
        yield SessionRunner(
            agent=IntakeAgent(model, max_llm_calls=settings.max_llm_calls_per_turn),
            repository=JsonFileConversationRepository(settings.data_dir),
            clock=SystemClock(),
            ids=UuidIds(),
            ticket_ids=SpeakableTicketIds(),
        )


def make_text_channel() -> Channel:
    return TextChannel(sys.stdin, sys.stdout)
