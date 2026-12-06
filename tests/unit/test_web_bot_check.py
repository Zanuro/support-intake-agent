"""Optional bot protection (TASK-033): Cloudflare Turnstile's token checked server-side on
/api/start. A rejected token refuses the start; Turnstile itself failing (down, slow, a broken
answer, our own secret refused) fails open. httpx MockTransport only: no network."""

import json
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from intake_agent.web.bot_check import NoBotCheck, TurnstileCheck, Verdict

SITE_KEY = "0x4AAAAAAA-test-site-key"
SECRET = "0x4AAAAAAA-test-secret-not-real"
TOKEN = "turnstile-token-from-the-widget"


class Siteverify:
    """Cloudflare's siteverify endpoint in process."""

    def __init__(self, answer=None, *, status=200, raises=None, body=None):
        self.answer = answer if answer is not None else {"success": True, "error-codes": []}
        self.status = status
        self.raises = raises
        self.body = body
        self.forms: list[dict[str, list[str]]] = []
        self.urls: list[str] = []

    def handle(self, request):
        self.urls.append(str(request.url))
        self.forms.append(parse_qs(request.content.decode()))
        if self.raises is not None:
            raise self.raises
        if self.body is not None:
            return httpx.Response(self.status, text=self.body)
        return httpx.Response(self.status, json=self.answer)


def check(endpoint):
    return TurnstileCheck(
        SITE_KEY, SecretStr(SECRET), transport=httpx.MockTransport(endpoint.handle), timeout_s=1.0
    )


async def test_a_good_token_passes_and_is_verified_with_the_secret():
    endpoint = Siteverify()

    result = await check(endpoint).verify(TOKEN)

    assert result.verdict is Verdict.PASSED
    assert endpoint.urls == ["https://challenges.cloudflare.com/turnstile/v0/siteverify"]
    assert endpoint.forms[0]["secret"] == [SECRET] and endpoint.forms[0]["response"] == [TOKEN]
    assert "remoteip" not in endpoint.forms[0]  # the client address is not sent to Cloudflare


@pytest.mark.parametrize(
    "codes", [["invalid-input-response"], ["timeout-or-duplicate"], ["bad-request"]]
)
async def test_a_token_turnstile_refuses_is_rejected(codes):
    endpoint = Siteverify({"success": False, "error-codes": codes})

    result = await check(endpoint).verify(TOKEN)

    assert result.verdict is Verdict.REJECTED
    assert codes[0] in result.reason


@pytest.mark.parametrize("token", [None, "", "x" * 2049], ids=["none", "empty", "too_long"])
async def test_no_token_or_an_impossible_one_is_rejected_without_asking_turnstile(token):
    endpoint = Siteverify()

    result = await check(endpoint).verify(token)

    assert result.verdict is Verdict.REJECTED
    assert endpoint.forms == []


@pytest.mark.parametrize(
    "endpoint",
    [
        Siteverify(raises=httpx.ConnectError("unreachable")),
        Siteverify(raises=httpx.ReadTimeout("slow")),
        Siteverify(status=503, body="<html>down</html>"),
        Siteverify(body="not json"),
        Siteverify({"unexpected": "shape"}),
        Siteverify({"success": False, "error-codes": ["invalid-input-secret"]}),
        Siteverify({"success": False, "error-codes": ["internal-error"]}),
    ],
    ids=["unreachable", "timeout", "http_503", "not_json", "bad_shape", "our_secret", "internal"],
)
async def test_turnstile_failing_is_unavailable_not_a_rejection(endpoint):
    result = await check(endpoint).verify(TOKEN)

    assert result.verdict is Verdict.UNAVAILABLE
    assert SECRET not in result.reason and TOKEN not in result.reason


async def test_without_keys_there_is_no_check():
    result = await NoBotCheck().verify(None)

    assert result.verdict is Verdict.PASSED
    assert NoBotCheck().site_key is None


async def test_the_reason_never_carries_the_token_even_if_turnstile_echoes_it():
    """Cloudflare's codes are fixed words; anything else in the list is dropped."""
    answer = {"success": False, "error-codes": [TOKEN, "invalid-input-response"]}
    endpoint = Siteverify(answer)

    result = await check(endpoint).verify(TOKEN)

    assert result.verdict is Verdict.REJECTED
    assert TOKEN not in json.dumps(result.reason)
