"""Observability of the web path (TASK-033): request ids, one summary line per API request, JSON
log lines, and the day's aggregate counters written at the end of the request.

The handlers note what a request did in `RequestNotes` (on `request.state`); the middleware gives
the request an id (`X-Request-ID`, also on every log line of the request), times it, logs the
summary on `REQUEST_LOGGER` and adds the request's counts to the stats store, fail-open. Nothing
here logs customer text: conversation ids are random, models and error kinds come from code or
settings, and refusals carry the API's error code.
"""

import contextvars
import json
import logging
import re
import time
import uuid
from collections import Counter as Tally
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import Response

from intake_agent.clock import Clock
from intake_agent.session import SessionSnapshot
from intake_agent.web.stats import (
    DEGRADED,
    MODEL_FALLBACK_KIND,
    RATE_LIMITED,
    RATE_LIMITED_ERROR,
    REFUSED,
    StatsStore,
    StatsStoreError,
    error_counts,
    metric,
    step_counts,
)

log = logging.getLogger("intake_agent.web")
REQUEST_LOGGER = "intake_agent.web.requests"
request_log = logging.getLogger(REQUEST_LOGGER)
REQUEST_ID_HEADER = "X-Request-ID"
TEXT_FORMAT = "%(levelname)s %(name)s: %(message)s"
_REQUEST_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "intake_request_id", default=None
)
_FALLBACK_NOTE = re.compile(r"answered by (?P<model>[^\s(]+)")  # llm.port.Fallback.note
_API_PREFIX = "/api/"
_RECORD_FIELDS = ("stage", "kind")  # extras record_error adds (code-defined values)


@dataclass
class RequestNotes:
    """What one request did, noted by the handlers for the summary line and the stats."""

    conversation_id: str | None = None
    model: str | None = None
    fallback_used: bool = False
    error: str | None = None  # the API error code of a refused request
    error_kinds: list[str] = field(default_factory=list)  # new errors[] entries, "stage/kind"
    counts: Tally[str] = field(default_factory=Tally)

    def step(self, before: SessionSnapshot | None, after: SessionSnapshot) -> None:
        """A conversation request ran: `before` as the token brought it (None: a start)."""
        record = after.record
        self.conversation_id = record.conversation_id
        entries = record.errors[len(before.record.errors) if before is not None else 0 :]
        self.error_kinds += [f"{entry.stage}/{entry.kind}" for entry in entries]
        answered_by = [
            fallback_model(entry.message) for entry in entries if entry.kind == MODEL_FALLBACK_KIND
        ]
        used = [model for model in answered_by if model is not None]
        self.fallback_used = bool(used)
        self.model = used[-1] if used else record.metadata.models.get("chat")
        self.counts.update(step_counts(before, after))

    def problems(self, conversation_id: str, errors: list[tuple[str, str]]) -> None:
        """errors[] entries added outside a turn (e.g. a transcription problem)."""
        self.conversation_id = conversation_id
        self.error_kinds += [f"{stage}/{kind}" for stage, kind in errors]
        self.counts.update(error_counts(errors))

    def degraded(self, what: str) -> None:
        """A fail-open path served this request (a store or Turnstile that failed)."""
        self.counts[metric(DEGRADED, what)] += 1


def notes_of(request: Request) -> RequestNotes:
    notes = getattr(request.state, "notes", None)
    if not isinstance(notes, RequestNotes):
        notes = RequestNotes()
        request.state.notes = notes
    return notes


def note_refusal(request: Request, error: str) -> None:
    """Called by the error handlers: the request was refused with this API error code."""
    notes_of(request).error = error


def fallback_model(message: str) -> str | None:
    """The model a `model_fallback` errors[] entry says answered ("answered by <model> (…)")."""
    found = _FALLBACK_NOTE.search(message)
    return found.group("model") if found else None


def install_request_observer(app: FastAPI, stats: StatsStore | None, clock: Clock) -> None:
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if not request.url.path.startswith(_API_PREFIX):
            return await call_next(request)
        request_id = uuid.uuid4().hex
        token = _REQUEST_ID.set(request_id)
        notes = notes_of(request)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            duration_ms = round((time.perf_counter() - started) * 1000)
            response.headers[REQUEST_ID_HEADER] = request_id
            if notes.error is not None:
                notes.counts[metric(REFUSED, notes.error)] += 1
                if notes.error in {RATE_LIMITED_ERROR, "daily_start_limit"}:
                    notes.counts[RATE_LIMITED] += 1
            _summarise(request, response.status_code, duration_ms, request_id, notes)
            if stats is not None and notes.counts:
                await _write_stats(stats, clock, notes.counts)
            return response
        finally:
            _REQUEST_ID.reset(token)

    app.middleware("http")(observe)


def _summarise(
    request: Request, status: int, duration_ms: int, request_id: str, notes: RequestNotes
) -> None:
    fields = {
        "request_id": request_id,
        "method": request.method,
        "route": request.url.path,
        "status": status,
        "duration_ms": duration_ms,
        "conversation_id": notes.conversation_id,
        "model": notes.model,
        "fallback_used": notes.fallback_used,
        "error": notes.error,
        "error_kinds": notes.error_kinds,
    }
    route = request.url.path
    request_log.info(
        "%s %s %s %d ms", request.method, route, status, duration_ms, extra={"fields": fields}
    )


async def _write_stats(stats: StatsStore, clock: Clock, counts: Tally[str]) -> None:
    try:
        await stats.add(clock.now().astimezone(UTC).date(), dict(counts))
    except StatsStoreError as exc:
        log.warning("stats write failed (%s): the request is not counted", exc)


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line (Vercel's log view and `vercel logs` show it as is): time, level,
    logger, message, the request id, and the record's code-defined fields. An exception is named
    by its type only (its message may quote customer text)."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = _REQUEST_ID.get()
        if request_id is not None:
            entry["request_id"] = request_id
        for name in _RECORD_FIELDS:
            value = getattr(record, name, None)
            if isinstance(value, str):
                entry[name] = value
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            entry.update({str(k): v for k, v in fields.items()})
        if record.exc_info and record.exc_info[0] is not None:
            entry["exception"] = record.exc_info[0].__name__
        return json.dumps(entry, default=str)


class TextLogFormatter(logging.Formatter):
    """The plain format, with the request id and the record's fields appended as key=value."""

    def __init__(self) -> None:
        super().__init__(TEXT_FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            shown = (f"{k}={v}" for k, v in fields.items() if v not in (None, [], False))
            return f"{line} {' '.join(shown)}"
        request_id = _REQUEST_ID.get()
        return f"{line} request_id={request_id}" if request_id is not None else line


def configure_logging(level: str, log_format: str) -> None:
    """Root logging on stderr at `level`, as text or JSON lines; the request summaries are always
    on (INFO), whatever the level, so production keeps one line per request at WARNING."""
    handler = logging.StreamHandler()
    formatter = JsonLogFormatter() if log_format == "json" else TextLogFormatter()
    handler.setFormatter(formatter)
    logging.basicConfig(level=level, handlers=[handler])
    request_log.setLevel(logging.INFO)
