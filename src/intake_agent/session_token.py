"""Session token: a `SessionSnapshot` signed for a round trip through the browser (ADR-I).

`<payload>.<signature>`: payload = base64url(zlib(JSON of the snapshot + issued-at)), signature =
base64url(HMAC-SHA256(secret, payload)). The browser can read but not change it.
"""

import base64
import binascii
import hashlib
import hmac
import zlib
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ValidationError

from intake_agent.session import SessionSnapshot

SEPARATOR = "."
MAX_TOKEN_CHARS = 256 * 1024  # bigger is refused unread (a 20-turn conversation is far smaller)
MAX_AGE = timedelta(hours=1)  # an idle conversation expires; the customer starts a new one


class TokenProblem(StrEnum):
    """Why a token was refused (logged; the customer only hears that the conversation expired)."""

    BAD_FORMAT = "bad_format"  # not `<payload>.<signature>` (e.g. truncated)
    BAD_SIGNATURE = "bad_signature"  # changed, or signed with another secret
    EXPIRED = "expired"  # issued more than MAX_AGE ago
    TOO_LARGE = "too_large"  # more than MAX_TOKEN_CHARS
    BAD_PAYLOAD = "bad_payload"  # signed, but not a snapshot this version can read


class InvalidSessionTokenError(Exception):
    """The token can't be trusted or used; nothing in it was read."""

    def __init__(self, reason: TokenProblem, message: str) -> None:
        super().__init__(f"{reason}: {message}")
        self.reason = reason


class _Envelope(BaseModel):
    issued_at: datetime
    snapshot: SessionSnapshot


def encode(snapshot: SessionSnapshot, secret: str | bytes, now: datetime) -> str:
    """Sign the snapshot, issued `now`."""
    envelope = _Envelope(issued_at=now, snapshot=snapshot)
    payload = _b64encode(zlib.compress(envelope.model_dump_json().encode()))
    token = f"{payload}{SEPARATOR}{_sign(payload, secret)}"
    _check_size(token)  # never hand out a token that `decode` would refuse
    return token


def decode(token: str, secret: str | bytes, now: datetime) -> SessionSnapshot:
    """The snapshot inside a token this server signed."""
    _check_size(token)  # before anything else: decoding cost stays bounded
    parts = token.split(SEPARATOR)
    if len(parts) != 2 or not token.isascii():  # compare_digest needs ASCII
        raise InvalidSessionTokenError(TokenProblem.BAD_FORMAT, "not <payload>.<signature>")
    payload, signature = parts
    if not hmac.compare_digest(signature, _sign(payload, secret)):  # constant time
        raise InvalidSessionTokenError(TokenProblem.BAD_SIGNATURE, "the signature does not match")
    envelope = _open(payload)
    if now - envelope.issued_at > MAX_AGE:
        raise InvalidSessionTokenError(TokenProblem.EXPIRED, f"issued {envelope.issued_at}")
    return envelope.snapshot


def _open(payload: str) -> _Envelope:
    """The signed payload back as an envelope; signed but unreadable is still refused (e.g. a
    token from a version with another snapshot shape)."""
    try:
        return _Envelope.model_validate_json(zlib.decompress(_b64decode(payload)))
    except (binascii.Error, zlib.error, ValidationError) as exc:
        problem = type(exc).__name__
        raise InvalidSessionTokenError(TokenProblem.BAD_PAYLOAD, problem) from exc


def _check_size(token: str) -> None:
    if len(token) > MAX_TOKEN_CHARS:
        raise InvalidSessionTokenError(
            TokenProblem.TOO_LARGE, f"{len(token)} characters, the limit is {MAX_TOKEN_CHARS}"
        )


def _sign(payload: str, secret: str | bytes) -> str:
    key = secret.encode() if isinstance(secret, str) else secret
    if not key:  # anyone could sign with an empty key
        raise ValueError("the session secret is empty: set INTAKE_SESSION_SECRET")
    return _b64encode(hmac.new(key, payload.encode(), hashlib.sha256).digest())


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
