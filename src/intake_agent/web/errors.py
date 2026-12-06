"""How the web API refuses a request: JSON `{error, line}` with a line the page shows the customer.

One place maps every refusal (bad token, closed conversation, malformed body, limits) and every
unexpected error to its status and line. Logs carry only kinds and places, never customer text.
"""

import logging
import traceback
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from intake_agent.session import SessionClosedError
from intake_agent.session_token import InvalidSessionTokenError
from intake_agent.web.error_reporting import report_unexpected
from intake_agent.web.observe import note_refusal

log = logging.getLogger("intake_agent.web")

SESSION_EXPIRED = "This conversation expired, please start a new one."
CONVERSATION_CLOSED = "This conversation has ended. Start a new one if there is anything else."
BAD_REQUEST = "Sorry, something went wrong with that request. Please reload the page."
INTERNAL_LINE = "Sorry, something went wrong on our side. Please try again in a moment."
HTTP_BAD_REQUEST = 400
HTTP_FORBIDDEN = 403
HTTP_CONFLICT = 409
HTTP_TOO_LARGE = 413
HTTP_TOO_MANY_REQUESTS = 429
HTTP_INTERNAL_ERROR = 500
HTTP_UNAVAILABLE = 503


class ApiError(BaseModel):
    """Every refused request: a machine-readable `error` and a `line` to show the customer."""

    error: str
    line: str


class RequestRefusedError(Exception):
    """A request the API won't run (too long, empty, over the limit); nothing was stored."""

    def __init__(
        self, status: int, error: str, line: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(error)
        self.status = status
        self.error = error
        self.line = line
        self.headers = headers or {}


def refused(
    status: int, error: str, line: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    body = ApiError(error=error, line=line).model_dump()
    return JSONResponse(body, status_code=status, headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    app.middleware("http")(_unexpected_errors)
    app.add_exception_handler(InvalidSessionTokenError, _invalid_session)
    app.add_exception_handler(RequestValidationError, _malformed)
    app.add_exception_handler(SessionClosedError, _closed)
    app.add_exception_handler(RequestRefusedError, _refused)


async def _unexpected_errors(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """The last line of defence: a bug becomes a generic 500 line. The log names the exception
    type and where it was raised, never its message (it may quote customer text); the server's
    own error log never sees it either."""
    try:
        return await call_next(request)
    except Exception as exc:  # the boundary: anything unhandled below
        where = "".join(traceback.format_tb(exc.__traceback__))
        name, method, path = type(exc).__name__, request.method, request.url.path
        log.error("unexpected %s in %s %s\n%s", name, method, path, where)
        report_unexpected(exc)  # Sentry, when SENTRY_DSN is set (scrubbed before it leaves)
        note_refusal(request, "internal")
        return refused(HTTP_INTERNAL_ERROR, "internal", INTERNAL_LINE)


async def _invalid_session(request: Request, exc: Exception) -> Response:
    reason = exc.reason if isinstance(exc, InvalidSessionTokenError) else type(exc).__name__
    log.info("refused a session token: %s", reason)
    note_refusal(request, "invalid_session")
    return refused(HTTP_BAD_REQUEST, "invalid_session", SESSION_EXPIRED)


async def _malformed(request: Request, exc: Exception) -> Response:
    """FastAPI's default 422 echoes the input (customer text); only the places go to the log."""
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    where = sorted({".".join(str(part) for part in e["loc"]) for e in errors})
    log.info("refused a malformed request: %s", ", ".join(where))
    note_refusal(request, "bad_request")
    return refused(HTTP_BAD_REQUEST, "bad_request", BAD_REQUEST)


async def _closed(request: Request, exc: Exception) -> Response:
    log.info("refused a turn: %s", exc)
    note_refusal(request, "conversation_closed")
    return refused(HTTP_CONFLICT, "conversation_closed", CONVERSATION_CLOSED)


async def _refused(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestRefusedError):  # registered for RequestRefusedError only
        raise exc
    log.info("refused a request: %s", exc.error)
    note_refusal(request, exc.error)
    return refused(exc.status, exc.error, exc.line, exc.headers)
