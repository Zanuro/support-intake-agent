"""Vercel Routing Middleware: the hosted demo asks for a password (TASK-057).

Vercel runs this before its cache on every request, so it covers the page from `public/` and the
API alike. The browser shows its own sign-in box (HTTP Basic); any user name works and the password
is the INTAKE_PAGE_PASSWORD environment variable, set in the Vercel project only. It is never in
the repository. Unset or blank, the demo is closed (503), not open.

Two exact paths stay open: /api/health (monitoring, `make test-live`) and the daily cron
/api/ops/expire-events, which sends its own `Authorization: Bearer <CRON_SECRET>`. So does the
recorded-demo gallery under /demo/ with the stylesheet it uses (TASK-068): static files that spend
no model quota, linked from the README as the demo video. A path with `..` or a percent escape is
never open, so nothing outside /demo/ is reached through it.

Vercel runs this file with only the `vercel.proxy` dependency group installed (pyproject.toml), so
it imports nothing from the app: the standard library and vercel.proxy only. `make web` and the
Docker image don't use it.
"""

import base64
import binascii
import hashlib
import hmac
import os

from vercel.proxy import ContinueResponse, PlainTextResponse, Proxy, Request, Response

PASSWORD_VARIABLE = "INTAKE_PAGE_PASSWORD"
OPEN_PATHS = frozenset({"/api/health", "/api/ops/expire-events", "/demo", "/styles.css"})
OPEN_PREFIX = "/demo/"
CHALLENGE = 'Basic realm="Nimbus Gear demo", charset="UTF-8"'
NOT_SET = (
    "The demo is closed: INTAKE_PAGE_PASSWORD is not set. Fix: set it in the Vercel project "
    "(vercel env add INTAKE_PAGE_PASSWORD production) and redeploy."
)
NO_STORE = {"Cache-Control": "no-store"}


def _given_password(authorization: str) -> str | None:
    """The password from an `Authorization: Basic base64(user:password)` header, else None."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(token.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    _, colon, password = decoded.partition(":")
    return password if colon else None


def _matches(given: str, password: str) -> bool:
    # Compare digests: equal lengths, so the time taken says nothing about the password.
    return hmac.compare_digest(
        hashlib.sha256(given.encode()).digest(), hashlib.sha256(password.encode()).digest()
    )


def is_open(path: str) -> bool:
    """Paths served without the password: the exact OPEN_PATHS, and files under /demo/."""
    if path in OPEN_PATHS:
        return True
    return path.startswith(OPEN_PREFIX) and ".." not in path and "%" not in path


def guard(request: Request) -> Response:
    if is_open(request.url.path):
        return ContinueResponse()
    password = os.environ.get(PASSWORD_VARIABLE, "")
    if not password.strip():
        return PlainTextResponse(NOT_SET, status_code=503, headers=NO_STORE)
    given = _given_password(request.headers.get("authorization", ""))
    if given is not None and _matches(given, password):
        return ContinueResponse()
    return PlainTextResponse(
        "This demo needs a password.",
        status_code=401,
        headers={"WWW-Authenticate": CHALLENGE, **NO_STORE},
    )


proxy = Proxy(fallback=guard)
