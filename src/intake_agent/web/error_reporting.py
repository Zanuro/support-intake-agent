"""Optional error reporting to Sentry (TASK-033): on only when SENTRY_DSN is set.

The SDK collects no PII (no user, cookies, bodies, query strings or frame variables), and every
event and breadcrumb passes `scrub_event` / `scrub_breadcrumb` before it leaves the process: the
request keeps only its method, URL and a few harmless headers; exception messages (they can quote
customer text) become "[scrubbed]", the type and stack frames stay; every remaining string loses
emails, order numbers, session tokens, API keys, database URLs and long hex secrets. The same rule
as the logs (`error_log.py`, `redaction.py`): what failed and where, never what the customer said.
"""

import logging
import re
from typing import cast

import sentry_sdk
from pydantic import SecretStr
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport
from sentry_sdk.types import Breadcrumb, BreadcrumbHint, Event, Hint

SCRUBBED = "[scrubbed]"
_PATTERNS = [
    (re.compile(r"postgres(?:ql)?://\S+", re.IGNORECASE), "[database-url]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"\bN\s*G[\s-]*\d(?:[\s-]*\d){5}\b", re.IGNORECASE), "[order-number]"),
    (re.compile(r"\bbearer\s+\S+", re.IGNORECASE), "Bearer [token]"),
    (re.compile(r"\b(?:gsk|sk|pk|rk)_[A-Za-z0-9_-]{8,}"), "[api-key]"),
    (re.compile(r"[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"), "[token]"),  # session tokens
    (re.compile(r"\b[0-9A-Fa-f]{40,}\b"), "[secret]"),  # 64-hex secrets; 32-hex ids stay
]
_SAFE_HEADERS = {"user-agent", "content-type", "content-length", "accept", "accept-language"}
_REQUEST_KEYS = ("method", "url", "headers")


def scrub_text(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _scrub(value: object) -> object:
    """Every string inside `value` scrubbed; frame variables dropped."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {str(k): _scrub(v) for k, v in value.items() if k != "vars"}
    if isinstance(value, list | tuple):
        return [_scrub(item) for item in value]
    return value


def scrub_event(event: Event, hint: Hint) -> Event | None:
    data: dict[str, object] = dict(event)
    data.pop("user", None)
    request = data.get("request")
    if isinstance(request, dict):
        kept = {k: request[k] for k in _REQUEST_KEYS if k in request}
        headers = kept.get("headers")
        if isinstance(headers, dict):
            kept["headers"] = {k: v for k, v in headers.items() if k.lower() in _SAFE_HEADERS}
        data["request"] = kept
    exception = data.get("exception")
    if isinstance(exception, dict):
        for error in exception.get("values") or []:
            if isinstance(error, dict) and error.get("value"):
                error["value"] = SCRUBBED
    return cast(Event, _scrub(data))


def scrub_breadcrumb(crumb: Breadcrumb, hint: BreadcrumbHint) -> Breadcrumb | None:
    return cast(Breadcrumb, _scrub(dict(crumb)))


def init_error_reporting(
    dsn: SecretStr | None,
    environment: str | None,
    transport: type[Transport] | None = None,
) -> bool:
    """Sentry when `dsn` is set; True when reporting is on. `transport` keeps events in process
    (tests). Log lines become breadcrumbs only: errors are captured as exceptions where caught."""
    if dsn is None:
        return False
    sentry_sdk.init(
        dsn=dsn.get_secret_value(),
        environment=environment,
        transport=transport,
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": sorted(_SAFE_HEADERS)}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "stack_frame_variables": False,
            "database_query_data": False,
        },
        max_request_body_size="never",
        before_send=scrub_event,
        before_breadcrumb=scrub_breadcrumb,
        integrations=[LoggingIntegration(level=logging.INFO, event_level=None)],
    )
    return True


def report_unexpected(error: BaseException) -> None:
    """A bug the API turned into its 500 line; nothing happens when reporting is off."""
    sentry_sdk.capture_exception(error)
