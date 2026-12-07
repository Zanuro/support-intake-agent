"""The web API (PRD 002, ADR-I): one HTTP request = one customer turn.

Every request builds a fresh `SessionRunner` (`WebServices.open_runner`); the conversation travels
between requests only inside the HMAC-signed session token, and the final record goes back to the
browser (nothing is stored on the server).
"""

import logging
import math
import secrets
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, timedelta
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr

from intake_agent import session_token
from intake_agent.channels import Utterance
from intake_agent.clock import Clock
from intake_agent.domain.language import Language
from intake_agent.domain.record import ChannelKind, ConversationRecord, ErrorStage, SttInfo
from intake_agent.domain.ticket import ProposedValues
from intake_agent.error_log import record_error
from intake_agent.session import InvalidDraftError, SessionRunner, SessionSnapshot, SessionStep
from intake_agent.speech import RecordedAudio, RecordingToText, SpeechError, Transcript
from intake_agent.storage.port import StorageError
from intake_agent.web.bot_check import BotCheck, NoBotCheck, Verdict
from intake_agent.web.errors import (
    HTTP_BAD_REQUEST,
    HTTP_FORBIDDEN,
    HTTP_TOO_LARGE,
    HTTP_TOO_MANY_REQUESTS,
    HTTP_UNAVAILABLE,
    RequestRefusedError,
    install_error_handlers,
)
from intake_agent.web.observe import RequestNotes, install_request_observer, notes_of
from intake_agent.web.ratelimit import LimitDecision
from intake_agent.web.stats import (
    STATS_DAYS,
    StatsReport,
    StatsStore,
    StatsStoreError,
    day_stats,
)
from intake_agent.web.view import SessionView, session_view

log = logging.getLogger("intake_agent.web")

MESSAGE_TOO_LONG = "That message is too long. Please keep it under {limit} characters."
EMPTY_MESSAGE = "I didn't get a message. Please type your answer and send it again."
MAX_MESSAGE_CHARS = 1000  # PRD 002 contract 4
MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_AUDIO_S = 30.0
DIDNT_CATCH = "Sorry, I didn't catch that. Please try again, or type your answer."
NOT_SURE = "I'm not sure I heard that right. Please check the text and press Send, or try again."
EMPTY_TRANSCRIPT = "empty_transcript"  # the same errors[] kinds as the voice channel
LOW_CONFIDENCE = "low_confidence"
AUDIO_TOO_LONG = "That recording is too long. Please keep it under 30 seconds, or type your answer."
UNAVAILABLE = "Sorry, the demo is temporarily unavailable. Please try again later."
TOO_MANY_REQUESTS = "You're sending messages very fast. Please wait a moment and try again."
STATS_UNAVAILABLE = "The usage stats are not available right now. Please try again later."
STATS_CACHE = "public, max-age=60, s-maxage=60"  # the CDN answers repeat views for a minute
BOT_CHECK_FAILED = (
    "Sorry, we couldn't confirm you're a person. Please reload the page and try again."
)


class Health(BaseModel):
    """`GET /api/health`: whether the demo can hold a conversation, and on which models (the page
    shows the model name). Never carries a key or the session secret."""

    ok: bool
    mode: str  # "hosted" (OpenAI-compatible endpoint) or "offline" (Fakes) or "local" (Ollama)
    chat_model: str
    stt_model: str
    # The model that answers when the chat model is rate limited (TASK-022); null = none.
    chat_fallback_model: str | None = None
    problems: list[str] = []  # what to fix, when not ok
    # Cloudflare Turnstile's public site key (TASK-033): the page renders the widget; null = off.
    turnstile_site_key: str | None = None
    memory: str = "off"  # memory across sessions (PRD 005): off, files, postgres or upstash
    rate_limit: str = "memory"  # where the per-client limits are counted (TASK-033)
    event_archive_days: int | None = None
    stats: str = "off"  # daily aggregate counters (TASK-033): off or postgres


class ExpiringArchive(Protocol):
    async def purge_expired(self) -> int: ...


class RequestLimiter(Protocol):
    async def check(self, client: str, *, starting: bool = False) -> LimitDecision:
        """Count a conversation request (`starting`: one that opens a conversation)."""
        ...


@dataclass(frozen=True)
class WebServices:
    """What the API needs, injected (Fakes in tests, the hosted adapters on Vercel)."""

    open_runner: Callable[[], AbstractAsyncContextManager[SessionRunner]]
    recogniser: RecordingToText
    secret: SecretStr
    clock: Clock
    limiter: RequestLimiter  # per-client limits on conversation requests (TASK-033: shared)
    health: Callable[[], Awaitable[Health]]
    # Configuration problems (e.g. no session secret in hosted mode): conversations are refused
    # with a 503 line, /api/health lists them for the owner.
    problems: tuple[str, ...] = ()
    # Optional Turnstile check on conversation starts (TASK-033).
    bot_check: BotCheck = field(default_factory=NoBotCheck)
    # Daily aggregate counters (TASK-033); None = off (`/api/stats` says so).
    stats: StatsStore | None = None
    archived_runner: Callable[[], AbstractAsyncContextManager[SessionRunner]] | None = None
    archive_cleanup: ExpiringArchive | None = None
    cron_secret: SecretStr | None = None


def client_address(request: Request) -> str:
    """The caller's IP: the first `X-Forwarded-For` hop (Vercel's edge sets it), else the peer."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class StartRequest(BaseModel):
    # The Turnstile widget's token, when bot protection is on (TASK-033).
    turnstile_token: str | None = Field(default=None, max_length=4096)
    resume_fields: ProposedValues | None = None
    language: Language = Language.EN


class EndRequest(BaseModel):
    token: str


class TurnRequest(EndRequest):
    text: str
    # How a spoken turn was heard, as /api/transcribe returned it (bounded by SttInfo's checks;
    # it only describes the customer's own turn).
    stt: SttInfo | None = None


class TranscribeResponse(BaseModel):
    """What was heard; `line` is set instead when the page should ask again (nothing usable)."""

    text: str
    language: str | None
    line: str | None = None
    stt: SttInfo | None = None  # how it was heard: send it back with the turn
    token: str | None = None  # the conversation with the problem in errors[], when one was sent


class StepResponse(BaseModel):
    replies: list[str]
    token: str
    view: SessionView
    record: ConversationRecord | None = None  # the final record, once the conversation closed


def create_app(services: WebServices) -> FastAPI:
    app = FastAPI(
        title="Nimbus Gear support intake", docs_url=None, redoc_url=None, openapi_url=None
    )
    install_error_handlers(app)
    install_request_observer(app, services.stats, services.clock)  # outermost: sees every answer
    api = _Conversations(services)
    limited = [Depends(api.available), Depends(api.within_limit)]
    starting = [Depends(api.available), Depends(api.within_start_limit)]
    app.add_api_route("/api/ops/expire-events", api.expire_events, methods=["GET"])
    app.add_api_route("/api/health", api.health, methods=["GET"])
    app.add_api_route(
        "/api/stats", api.stats, methods=["GET"], dependencies=[Depends(api.within_limit)]
    )
    app.add_api_route("/api/start", api.start, methods=["POST"], dependencies=starting)
    app.add_api_route("/api/turn", api.turn, methods=["POST"], dependencies=limited)
    app.add_api_route("/api/end", api.end, methods=["POST"], dependencies=limited)
    app.add_api_route("/api/transcribe", api.transcribe, methods=["POST"], dependencies=limited)
    return app


class _Conversations:
    """The routes: every call builds what it needs from the injected services."""

    def __init__(self, services: WebServices) -> None:
        self._services = services

    def available(self) -> None:
        if self._services.problems:
            raise RequestRefusedError(HTTP_UNAVAILABLE, "unavailable", UNAVAILABLE)

    async def within_limit(self, request: Request) -> None:
        await self._limit(request, starting=False)

    async def within_start_limit(self, request: Request) -> None:
        """A conversation start also counts against the client's daily cap of starts."""
        await self._limit(request, starting=True)

    async def _limit(self, request: Request, *, starting: bool) -> None:
        decision = await self._services.limiter.check(client_address(request), starting=starting)
        if decision.fell_back:
            notes_of(request).degraded("rate_limit_store")
        if decision.retry_after is not None:
            headers = {"Retry-After": str(math.ceil(decision.retry_after))}
            if decision.daily:
                raise RequestRefusedError(
                    HTTP_TOO_MANY_REQUESTS,
                    "daily_start_limit",
                    "This connection has reached its daily limit for new conversations. "
                    "New conversations are available again at 00:00 UTC.",
                    headers,
                )
            raise RequestRefusedError(
                HTTP_TOO_MANY_REQUESTS, "too_many_requests", TOO_MANY_REQUESTS, headers
            )

    async def health(self) -> JSONResponse:
        report = await self._services.health()
        status = 200 if report.ok else HTTP_UNAVAILABLE
        return JSONResponse(report.model_dump(), status_code=status)

    async def expire_events(self, request: Request) -> JSONResponse:
        secret = self._services.cron_secret
        header = request.headers.get("authorization", "")
        if secret is None or not secrets.compare_digest(
            header.encode(), f"Bearer {secret.get_secret_value()}".encode()
        ):
            raise RequestRefusedError(HTTP_FORBIDDEN, "forbidden", "Unauthorized.")
        count = 0
        if self._services.archive_cleanup is not None:
            try:
                count = await self._services.archive_cleanup.purge_expired()
            except StorageError as exc:
                raise RequestRefusedError(
                    HTTP_UNAVAILABLE, "archive_unavailable", UNAVAILABLE
                ) from exc
        return JSONResponse({"deleted": count}, headers={"Cache-Control": "no-store"})

    async def stats(self) -> JSONResponse:
        """Aggregates only (`DayStats`), the last STATS_DAYS days, newest first."""
        report = StatsReport(enabled=False)
        if self._services.stats is not None:
            today = self._services.clock.now().astimezone(UTC).date()
            try:
                rows = await self._services.stats.read(today - timedelta(days=STATS_DAYS - 1))
            except StatsStoreError as exc:
                log.warning("stats read failed (%s)", exc)
                raise RequestRefusedError(
                    HTTP_UNAVAILABLE, "stats_unavailable", STATS_UNAVAILABLE
                ) from exc
            report = StatsReport(enabled=True, days=day_stats(rows))
        headers = {"Cache-Control": STATS_CACHE}
        return JSONResponse(report.model_dump(mode="json"), headers=headers)

    async def start(self, request: Request, body: StartRequest | None = None) -> StepResponse:
        notes = notes_of(request)
        await self._check_bot(body.turnstile_token if body is not None else None, notes)
        archived = self._services.archived_runner
        async with (archived or self._services.open_runner)() as runner:
            models = {"stt": self._services.recogniser.model_id}
            try:
                step = await runner.start(
                    ChannelKind.TEXT,
                    models=models,
                    resume_fields=body.resume_fields if body else None,
                    language=body.language if body else Language.EN,
                )
            except InvalidDraftError as exc:
                raise RequestRefusedError(HTTP_BAD_REQUEST, "invalid_draft", str(exc)) from exc
        step.snapshot.archive_events = archived is not None
        return self._respond(step, None, notes)

    async def _check_bot(self, token: str | None, notes: RequestNotes) -> None:
        """Turnstile refused the token → 403 with a line; Turnstile down → the start goes on."""
        result = await self._services.bot_check.verify(token)
        if result.verdict is Verdict.REJECTED:
            log.info("bot check rejected a start: %s", result.reason)
            raise RequestRefusedError(HTTP_FORBIDDEN, "bot_check_failed", BOT_CHECK_FAILED)
        if result.verdict is Verdict.UNAVAILABLE:
            log.warning("bot check unavailable (%s): letting the conversation start", result.reason)
            notes.degraded("bot_check")

    async def turn(self, request: Request, body: TurnRequest) -> StepResponse:
        _check_message(body.text)
        snapshot = self._snapshot_in(body.token)
        before = snapshot.model_copy(deep=True)  # the runner changes the snapshot it is given
        opener = self._services.archived_runner if snapshot.archive_events else None
        async with (opener or self._services.open_runner)() as runner:
            step = await runner.step(snapshot, Utterance(text=body.text, stt=body.stt))
        return self._respond(step, before, notes_of(request))

    async def end(self, request: Request, body: EndRequest) -> StepResponse:
        snapshot = self._snapshot_in(body.token)
        before = snapshot.model_copy(deep=True)
        opener = self._services.archived_runner if snapshot.archive_events else None
        async with (opener or self._services.open_runner)() as runner:
            step = await runner.end(snapshot)
        return self._respond(step, before, notes_of(request))

    async def transcribe(
        self, request: Request, audio: UploadFile, token: Annotated[str | None, Form()] = None
    ) -> TranscribeResponse:
        recording = await _read_recording(audio)
        notes = notes_of(request)
        try:
            heard = await self._services.recogniser.transcribe_file(recording)
        except SpeechError as exc:
            noted = self._note_problem(token, exc.kind, str(exc), logging.WARNING, notes)
            return TranscribeResponse(text="", language=None, line=DIDNT_CATCH, token=noted)
        if heard.duration_s > MAX_AUDIO_S:
            raise RequestRefusedError(HTTP_TOO_LARGE, "audio_too_long", AUDIO_TOO_LONG)
        return self._heard(heard, token, notes)

    def _heard(
        self, heard: Transcript, token: str | None, notes: RequestNotes
    ) -> TranscribeResponse:
        """Words to send as a turn, words to check first (unsure), or nothing heard."""
        if heard.is_empty:  # ordinary: silence or noise, the customer is asked again
            said = f"no words heard in {heard.duration_s:.1f} s of audio"
            noted = self._note_problem(token, EMPTY_TRANSCRIPT, said, logging.INFO, notes)
            return TranscribeResponse(text="", language=None, line=DIDNT_CATCH, token=noted)
        stt = SttInfo(
            confidence=heard.confidence,
            language=heard.language,
            audio_ms=round(heard.duration_s * 1000),
        )
        if not heard.low_confidence:
            return TranscribeResponse(text=heard.text, language=heard.language, stt=stt)
        said = f"confidence {heard.confidence:.2f} is below the minimum"
        noted = self._note_problem(token, LOW_CONFIDENCE, said, logging.INFO, notes)
        return TranscribeResponse(  # shown in the input box for the customer to fix, not sent
            text=heard.text, language=heard.language, line=NOT_SURE, stt=stt, token=noted
        )

    def _note_problem(
        self, token: str | None, kind: str, message: str, level: int, notes: RequestNotes
    ) -> str | None:
        """Record a speech problem in the conversation's errors[] (as the voice channel does) and
        hand back its new token; None when no open conversation was sent."""
        if token is None:
            log.log(level, "transcription problem outside a conversation: %s", kind)
            return None
        snapshot = self._snapshot_in(token)
        if snapshot.state.closed:
            return None
        now = self._services.clock.now()
        record_error(snapshot.record, now, ErrorStage.STT, kind, message, level=level)
        notes.problems(snapshot.record.conversation_id, [(str(ErrorStage.STT), kind)])
        return session_token.encode(snapshot, self._secret, now)

    def _snapshot_in(self, token: str) -> SessionSnapshot:
        return session_token.decode(token, self._secret, self._services.clock.now())

    def _respond(
        self, step: SessionStep, before: SessionSnapshot | None, notes: RequestNotes
    ) -> StepResponse:
        if before is not None:
            step.snapshot.archive_events = before.archive_events
        notes.step(before, step.snapshot)
        token = session_token.encode(step.snapshot, self._secret, self._services.clock.now())
        closed = step.snapshot.state.closed
        return StepResponse(
            replies=step.replies,
            token=token,
            view=session_view(step.snapshot),
            record=step.snapshot.record if closed else None,
        )

    @property
    def _secret(self) -> str:
        return self._services.secret.get_secret_value()


async def _read_recording(audio: UploadFile) -> RecordedAudio:
    """The upload as is (never decoded here), refused unread past MAX_AUDIO_BYTES."""
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise RequestRefusedError(HTTP_TOO_LARGE, "audio_too_large", AUDIO_TOO_LONG)
    return RecordedAudio(
        data=data,
        content_type=audio.content_type or "application/octet-stream",
        filename=audio.filename or "recording",
    )


def _check_message(text: str) -> None:
    if not text.strip():
        raise RequestRefusedError(HTTP_BAD_REQUEST, "empty_message", EMPTY_MESSAGE)
    if len(text) > MAX_MESSAGE_CHARS:
        raise RequestRefusedError(
            HTTP_TOO_LARGE, "message_too_long", MESSAGE_TOO_LONG.format(limit=MAX_MESSAGE_CHARS)
        )
