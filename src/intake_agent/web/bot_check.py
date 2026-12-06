"""Optional bot protection on conversation starts (TASK-033): Cloudflare Turnstile.

The page renders the widget when /api/health hands it a site key; /api/start sends the widget's
token, which `TurnstileCheck` verifies server-side (siteverify, a fresh httpx client per call, a
short timeout). Three outcomes: PASSED, REJECTED (no token, or Turnstile refused it: the start is
refused with a customer line) and UNAVAILABLE (Turnstile down, slow, answering nonsense, or refusing
our own secret: the start goes on, logged at WARNING; the rate limits still bound abuse). Reasons
hold Cloudflare's fixed error codes or an exception class, never the token or the secret.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
DEFAULT_TIMEOUT_S = 3.0
MAX_TOKEN_CHARS = 2048  # Cloudflare's documented maximum
# Codes that say our side is wrong (secret) or Cloudflare's, not the visitor: fail open.
_NOT_THE_VISITOR = {"missing-input-secret", "invalid-input-secret", "internal-error"}
# Cloudflare's documented codes; anything else in a reply is dropped from the reason.
_KNOWN_CODES = _NOT_THE_VISITOR | {
    "missing-input-response",
    "invalid-input-response",
    "bad-request",
    "timeout-or-duplicate",
}


class Verdict(StrEnum):
    PASSED = "passed"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class BotCheckResult:
    verdict: Verdict
    reason: str = ""


class BotCheck(Protocol):
    @property
    def site_key(self) -> str | None:
        """The widget's public site key for the page; None = no check."""
        ...

    async def verify(self, token: str | None) -> BotCheckResult: ...


class NoBotCheck:
    """Bot protection off (the default): every start passes."""

    @property
    def site_key(self) -> str | None:
        return None

    async def verify(self, token: str | None) -> BotCheckResult:
        return BotCheckResult(Verdict.PASSED, "off")


class _Siteverify(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    success: bool
    error_codes: list[str] = Field(default=[], alias="error-codes")


class TurnstileCheck:
    def __init__(
        self,
        site_key: str,
        secret: SecretStr,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
        verify_url: str = TURNSTILE_VERIFY_URL,
    ) -> None:
        self._site_key = site_key
        self._secret = secret
        self._timeout_s = timeout_s
        self._transport = transport
        self._verify_url = verify_url

    @property
    def site_key(self) -> str | None:
        return self._site_key

    async def verify(self, token: str | None) -> BotCheckResult:
        if not token:
            return BotCheckResult(Verdict.REJECTED, "missing-input-response")
        if len(token) > MAX_TOKEN_CHARS:
            return BotCheckResult(Verdict.REJECTED, "token too long")
        form = {"secret": self._secret.get_secret_value(), "response": token}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                response = await client.post(self._verify_url, data=form)
        except httpx.HTTPError as exc:
            return BotCheckResult(Verdict.UNAVAILABLE, type(exc).__name__)
        if response.status_code != httpx.codes.OK:
            return BotCheckResult(Verdict.UNAVAILABLE, f"HTTP {response.status_code}")
        try:
            answer = _Siteverify.model_validate_json(response.content)
        except ValidationError:
            return BotCheckResult(Verdict.UNAVAILABLE, "bad_response")
        if answer.success:
            return BotCheckResult(Verdict.PASSED)
        codes = sorted(set(answer.error_codes) & _KNOWN_CODES)
        reason = ",".join(codes) or "refused"
        if set(codes) & _NOT_THE_VISITOR:
            return BotCheckResult(Verdict.UNAVAILABLE, reason)
        return BotCheckResult(Verdict.REJECTED, reason)
