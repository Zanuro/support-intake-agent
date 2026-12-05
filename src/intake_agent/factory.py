"""Composition root: the only place that reads settings and picks adapters."""

import sys

from intake_agent.agent import IntakeAgent
from intake_agent.channels import Channel, TextChannel
from intake_agent.clock import SystemClock, UuidIds
from intake_agent.config import Settings
from intake_agent.llm import ChatModel, FakeChatModel
from intake_agent.session import SessionRunner
from intake_agent.storage import JsonFileConversationRepository


class StartupError(Exception):
    """The app can't start with these settings; the message tells the user how to fix it."""


def make_chat_model(settings: Settings) -> ChatModel:
    if settings.use_fakes:
        return FakeChatModel()
    raise StartupError(
        "the local LLM adapter (Ollama) is not built yet (TASK-003). "
        "Set INTAKE_USE_FAKES=true to chat with the offline Fake model."
    )


def build_session_runner(settings: Settings) -> SessionRunner:
    return SessionRunner(
        agent=IntakeAgent(make_chat_model(settings), max_llm_calls=settings.max_llm_calls_per_turn),
        repository=JsonFileConversationRepository(settings.data_dir),
        clock=SystemClock(),
        ids=UuidIds(),
    )


def make_text_channel() -> Channel:
    return TextChannel(sys.stdin, sys.stdout)
