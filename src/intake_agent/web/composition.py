"""Composition root of the web demo: settings → `WebServices` → the FastAPI app.

Vercel imports `api/index.py`, which calls `app_from_settings(Settings())`; `make web` runs
`local_app` (the same app plus the page from `public/`). Nothing here imports the local speech
stack (faster-whisper, Kokoro, sounddevice): the deployed bundle installs without it.
"""

import dataclasses
import logging
import secrets
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr, ValidationError

from intake_agent.clock import SystemClock
from intake_agent.config import Settings
from intake_agent.factory import (
    StartupError,
    load_knowledge_base,
    local_speech_to_text,
    make_memory,
    make_session_runner,
    open_models,
)
from intake_agent.knowledge import KnowledgeBase, NoKnowledge
from intake_agent.llm import ChatModelError
from intake_agent.llm.fallback import DailyCaps
from intake_agent.llm.openai_compatible import provider_label
from intake_agent.memory import CustomerMemory
from intake_agent.session import SessionRunner
from intake_agent.speech import RecordedAudio, RecordingToText, SpeechError, Transcript
from intake_agent.speech.fake import FakeSpeechToText
from intake_agent.speech.hosted_stt import OpenAICompatibleSpeechToText
from intake_agent.storage import InMemoryConversationRepository
from intake_agent.storage.port import ConversationRepository
from intake_agent.web.app import Health, WebServices, create_app
from intake_agent.web.bot_check import BotCheck, NoBotCheck, TurnstileCheck
from intake_agent.web.error_reporting import init_error_reporting
from intake_agent.web.limits import SlidingWindowLimiter
from intake_agent.web.observe import configure_logging
from intake_agent.web.postgres_stores import (
    EVENT_RETENTION_DAYS,
    PostgresEventArchive,
    PostgresRateLimitStore,
    PostgresStatsStore,
)
from intake_agent.web.ratelimit import InMemoryRateLimitStore, RateLimitStore, SharedRateLimiter
from intake_agent.web.stats import StatsStore

log = logging.getLogger("intake_agent.web")

PUBLIC_DIR = Path("public")  # the page, relative to the repo root (`make web` runs there)
NO_SECRET = "INTAKE_SESSION_SECRET is not set. Fix: set it to `openssl rand -hex 32`."
NO_KEY = "INTAKE_LLM_API_KEY is not set. Fix: set it to the hosted endpoint's API key."
NO_STT = "none (no INTAKE_LLM_API_KEY, and no local Whisper: `uv sync --extra local`)"
NO_LIMIT_DATABASE = (
    "INTAKE_RATE_LIMIT_STORE=postgres needs a database. Fix: set DATABASE_URL (the Neon "
    "integration sets it), POSTGRES_URL or INTAKE_MEMORY_DATABASE_URL."
)
NO_STATS_DATABASE = (
    "INTAKE_STATS=postgres needs a database. Fix: set DATABASE_URL (the Neon integration sets "
    "it), POSTGRES_URL or INTAKE_MEMORY_DATABASE_URL, or INTAKE_STATS=off."
)
HALF_TURNSTILE = (
    "Bot protection needs both INTAKE_TURNSTILE_SITE_KEY and INTAKE_TURNSTILE_SECRET. Fix: set "
    "both (Cloudflare dashboard → Turnstile), or neither to switch it off."
)


ReportingStarter = Callable[[SecretStr | None, str | None], bool]


def app_from_environment(
    load: Callable[[], Settings] = Settings, report: ReportingStarter = init_error_reporting
) -> FastAPI:
    """Vercel's entry: settings from the environment. An invalid one doesn't crash the function:
    the demo says it is unavailable and /api/health names the setting (never its value).
    `report` starts the optional error reporting (Sentry when SENTRY_DSN is set)."""
    try:
        settings = load()
    except ValidationError as exc:
        names = sorted({".".join(str(part) for part in e["loc"]) for e in exc.errors()})
        problem = f"Invalid setting(s): {', '.join(names)}. Fix the INTAKE_* environment variables."
        log.error("cannot start the web demo: invalid setting(s) %s", ", ".join(names))
        return create_app(_unavailable(problem))
    configure_logging(settings.log_level, settings.log_format)
    if report(settings.sentry_dsn, settings.sentry_environment):
        log.info("error reporting to Sentry is on")
    return app_from_settings(settings)


def _unavailable(problem: str) -> WebServices:
    """Offline pieces that never run: every conversation request is refused with a 503. Their
    settings are the defaults, never read from the environment that just failed validation."""
    services = services_from_settings(Settings.model_construct(use_fakes=True))

    async def health() -> Health:
        return Health(
            ok=False, mode="unavailable", chat_model="none", stt_model="none", problems=[problem]
        )

    return dataclasses.replace(services, health=health, problems=(problem,))


def app_from_settings(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    """The API as deployed. `transport` replaces the hosted endpoint's network (tests)."""
    return create_app(services_from_settings(settings, transport))


def local_app(load: Callable[[], Settings] = Settings) -> FastAPI:
    """`make web`: the API plus the page, like Vercel serves them (uvicorn --factory). Built like
    Vercel's entry, so an invalid setting serves the unavailable demo instead of a crash."""
    app = app_from_environment(load)
    app.mount("/", StaticFiles(directory=PUBLIC_DIR, html=True), name="page")
    return app


def services_from_settings(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> WebServices:
    knowledge, knowledge_problems = _knowledge(settings)
    memory, memory_problems = _memory(settings, transport)
    limit_store, limit_problems = _rate_limit_store(settings)
    bot_check, bot_problems = _bot_check(settings, transport)
    stats, stats_problems = _stats_store(settings)
    problems = (
        _config_problems(settings)
        + knowledge_problems
        + memory_problems
        + limit_problems
        + bot_problems
        + stats_problems
    )
    secret = _session_secret(settings)
    archive = None
    if settings.event_archive == "postgres":
        if (
            not settings.memory_database_url
            or not settings.archive_cron_secret
            or not settings.session_secret
        ):
            problems.append(
                "The event archive needs DATABASE_URL, INTAKE_SESSION_SECRET and CRON_SECRET."
            )
        else:
            archive = PostgresEventArchive(settings.memory_database_url, secret)
    recogniser = _recogniser(settings, transport)
    # The instance's memory of which models are over their daily quota: every request's models
    # share it, so a capped model is skipped until its cap ends, not asked again per request.
    caps = DailyCaps(SystemClock())

    @asynccontextmanager
    async def open_runner(
        archive_repo: ConversationRepository | None = None,
    ) -> AsyncGenerator[SessionRunner]:
        """A fresh runner per request: models checked once in /api/health, not per turn; the
        record lives in memory for the request and goes back to the browser."""
        async with open_models(
            settings, check_ready=False, transport=transport, caps=caps
        ) as models:
            yield make_session_runner(
                settings,
                models,
                archive_repo or InMemoryConversationRepository(),
                knowledge=knowledge,
                memory=memory,
            )

    async def health() -> Health:
        found = list(problems)
        if not found and not settings.use_fakes:
            found += await _readiness_problems(settings, recogniser, transport)
        return Health(
            ok=not found,
            mode=_mode(settings),
            chat_model=_chat_model(settings),
            stt_model=recogniser.model_id if recogniser is not None else NO_STT,
            chat_fallback_model=_chat_fallback_model(settings),
            problems=found,
            memory=settings.memory if memory is not None else "off",
            rate_limit=settings.rate_limit_store,
            turnstile_site_key=bot_check.site_key,
            stats=settings.stats,
            event_archive_days=EVENT_RETENTION_DAYS if archive is not None else None,
        )

    return WebServices(
        open_runner=open_runner,
        archived_runner=partial(open_runner, archive) if archive is not None else None,
        archive_cleanup=archive,
        cron_secret=settings.archive_cron_secret,
        recogniser=recogniser if recogniser is not None else FakeSpeechToText(),
        secret=secret,
        clock=SystemClock(),
        limiter=SharedRateLimiter(
            limit_store,
            secret=settings.rate_limit_secret or secret,
            per_minute=settings.web_requests_per_minute,
            starts_per_day=settings.web_starts_per_day,
            clock=SystemClock(),
            fallback=SlidingWindowLimiter(
                settings.web_requests_per_minute, timedelta(minutes=1), SystemClock()
            ),
            timeout_s=settings.rate_limit_timeout_s,
        ),
        health=health,
        problems=tuple(problems),
        bot_check=bot_check,
        stats=stats,
    )


def _knowledge(settings: Settings) -> tuple[KnowledgeBase, list[str]]:
    """The provided knowledge base, indexed once per instance (milliseconds; `knowledge_base/` sits
    at the function root, or INTAKE_KNOWLEDGE_DIR). A broken folder or article makes the demo
    unavailable with the problem in /api/health, like a missing setting (PRD 004)."""
    try:
        return load_knowledge_base(settings), []
    except StartupError as exc:
        log.error("cannot start the web demo: %s", exc)
        return NoKnowledge(), [str(exc)]


def _memory(
    settings: Settings, transport: httpx.AsyncBaseTransport | None
) -> tuple[CustomerMemory | None, list[str]]:
    """Memory across sessions (PRD 005): off unless INTAKE_MEMORY says otherwise (on Vercel:
    postgres, Neon via the Vercel integration). Switched on without its URL, token or secret, the
    demo is unavailable and /api/health names the setting, like a missing session secret.
    `transport` replaces the hosted store's network (tests)."""
    try:
        return make_memory(settings, transport=transport), []
    except StartupError as exc:
        log.error("cannot start the web demo: %s", exc)
        return None, [str(exc)]


def _rate_limit_store(settings: Settings) -> tuple[RateLimitStore, list[str]]:
    """Where the per-client limits are counted (TASK-033): this instance's memory, or Postgres
    (the memory database) shared by every instance. Postgres without a URL is a startup problem
    named in /api/health; a database that fails later fails open, request by request."""
    if settings.rate_limit_store == "memory":
        return InMemoryRateLimitStore(), []
    if settings.memory_database_url is None:
        log.error("cannot start the web demo: %s", NO_LIMIT_DATABASE)
        return InMemoryRateLimitStore(), [NO_LIMIT_DATABASE]
    store = PostgresRateLimitStore(
        settings.memory_database_url, timeout_s=settings.rate_limit_timeout_s
    )
    return store, []


def _stats_store(settings: Settings) -> tuple[StatsStore | None, list[str]]:
    """Daily aggregate counters in Postgres (the memory database) when INTAKE_STATS=postgres.
    Writes share the rate limit's short timeout and fail open."""
    if settings.stats == "off":
        return None, []
    if settings.memory_database_url is None:
        log.error("cannot start the web demo: %s", NO_STATS_DATABASE)
        return None, [NO_STATS_DATABASE]
    return PostgresStatsStore(
        settings.memory_database_url, timeout_s=settings.rate_limit_timeout_s
    ), []


def _bot_check(
    settings: Settings, transport: httpx.AsyncBaseTransport | None
) -> tuple[BotCheck, list[str]]:
    """Cloudflare Turnstile on conversation starts when both keys are set (TASK-033); one key
    alone is a startup problem named in /api/health. `transport` replaces the network (tests)."""
    site_key, secret = settings.turnstile_site_key, settings.turnstile_secret
    if site_key is None and secret is None:
        return NoBotCheck(), []
    if site_key is None or secret is None:
        log.error("cannot start the web demo: %s", HALF_TURNSTILE)
        return NoBotCheck(), [HALF_TURNSTILE]
    check = TurnstileCheck(
        site_key, secret, timeout_s=settings.turnstile_timeout_s, transport=transport
    )
    return check, []


def _config_problems(settings: Settings) -> list[str]:
    if settings.use_fakes:
        return []
    found = [] if settings.session_secret is not None else [NO_SECRET]
    if settings.llm_provider == "openai_compatible" and settings.llm_api_key is None:
        found.append(NO_KEY)
    return found


def _session_secret(settings: Settings) -> SecretStr:
    """The configured secret; offline (and only when none is set) a random one per process, so
    conversations end when the dev server restarts. Hosted without one, requests are refused
    (see `_config_problems`) and this random key is never used to sign anything."""
    if settings.session_secret is not None:
        return settings.session_secret
    if settings.use_fakes:
        log.info("no INTAKE_SESSION_SECRET: using a random one for this process")
    return SecretStr(secrets.token_hex(32))


def _recogniser(
    settings: Settings, transport: httpx.AsyncBaseTransport | None
) -> RecordingToText | None:
    if settings.use_fakes:
        return FakeSpeechToText()
    if settings.llm_api_key is None:
        return _local_recogniser(settings)
    return HostedRecogniser(settings, transport)


def _local_recogniser(settings: Settings) -> RecordingToText | None:
    """`make web` on Ollama: the page's microphone heard by the local Whisper `make voice` uses
    (TASK-065); it loads on the first spoken turn. None where the `local` extra isn't installed."""
    try:
        return local_speech_to_text(settings)
    except ImportError:
        return None


class HostedRecogniser:
    """Groq Whisper with a fresh HTTP client per request (no connection outlives the request
    that opened it: serverless instances freeze between requests)."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def model_id(self) -> str:
        return f"{provider_label(self._settings.llm_base_url)}:{self._settings.stt_hosted_model}"

    async def transcribe_file(self, recording: RecordedAudio) -> Transcript:
        async with self._client() as client:
            return await self._adapter(client).transcribe_file(recording)

    async def check_ready(self) -> None:
        async with self._client() as client:
            await self._adapter(client).check_ready()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._settings.llm_base_url,
            timeout=self._settings.stt_timeout_s,
            transport=self._transport,
        )

    def _adapter(self, client: httpx.AsyncClient) -> OpenAICompatibleSpeechToText:
        return OpenAICompatibleSpeechToText(
            client,
            self._settings.stt_hosted_model,
            api_key=self._settings.llm_api_key,
            min_confidence=self._settings.stt_min_confidence,
            provider=provider_label(self._settings.llm_base_url),
        )


async def _readiness_problems(
    settings: Settings,
    recogniser: RecordingToText | None,
    transport: httpx.AsyncBaseTransport | None,
) -> list[str]:
    """The hosted endpoint answers, takes the key and serves the models (messages are already
    scrubbed of the key by the adapters)."""
    try:
        async with open_models(settings, transport=transport):
            pass
    except StartupError as exc:
        cause = exc.cause
        kind = cause.kind if isinstance(cause, ChatModelError) else type(cause).__name__
        log.warning("health: the chat model is not ready (%s)", kind)
        return [str(exc.cause)]
    if isinstance(recogniser, HostedRecogniser):
        try:
            await recogniser.check_ready()
        except SpeechError as exc:
            log.warning("health: speech recognition is not ready (%s)", exc.kind)
            return [str(exc)]
    return []


def _mode(settings: Settings) -> str:
    if settings.use_fakes:
        return "offline"
    return "hosted" if settings.llm_provider == "openai_compatible" else "local"


def _chat_model(settings: Settings) -> str:
    return "fake-scripted" if settings.use_fakes else settings.llm_model


def _chat_fallback_model(settings: Settings) -> str | None:
    hosted = not settings.use_fakes and settings.llm_provider == "openai_compatible"
    return settings.llm_fallback_model if hosted else None
