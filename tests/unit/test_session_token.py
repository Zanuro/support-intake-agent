"""Signed session token (PRD 002 contract 2, ADR-I): the snapshot travels through the browser and
comes back unchanged, or is refused with a reason."""

import base64
import hashlib
import hmac
import secrets
import zlib
from datetime import UTC, datetime, timedelta

import pytest

from intake_agent.agent import IntakeAgent
from intake_agent.agent.summariser import Summariser
from intake_agent.clock import FakeClock, SequentialIds
from intake_agent.domain.record import ChannelKind
from intake_agent.llm import FakeChatModel
from intake_agent.session import SessionRunner, SessionSnapshot
from intake_agent.session_token import (
    MAX_TOKEN_CHARS,
    InvalidSessionTokenError,
    TokenProblem,
    decode,
    encode,
)
from intake_agent.storage import InMemoryConversationRepository, StorageError

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
SECRET = "test-secret-not-for-production"
# Answers to the unscripted Fake: invalid order number, then valid, the rest, a correction after
# the read-back and the confirmation.
CUSTOMER = [
    "NG-12",
    "NG-123456",
    "The tent pole snapped",
    "broken",
    "asap",
    "actually it's NG-654321",
    "yes",
]


async def every_snapshot_of_a_conversation():
    """Snapshots after every step of one conversation that touches every part of the snapshot:
    rejected values, a read-back, a correction, errors and the fallback store, a ticket, the
    summary."""
    model = FakeChatModel()  # the unscripted Fake keeps the field it asked for between turns
    runner = SessionRunner(
        agent=IntakeAgent(model),
        repository=InMemoryConversationRepository(fail_with=StorageError("read-only")),
        clock=FakeClock(NOW),
        ids=SequentialIds(),
        ticket_ids=SequentialIds(prefix="TKT"),
        summariser=Summariser(FakeChatModel(), timeout_s=5.0),
        fallback_repository=InMemoryConversationRepository(),
    )
    step = await runner.start(ChannelKind.VOICE, {"stt": "whisper-small"})
    snapshots = [step.snapshot]
    for said in CUSTOMER:
        step = await runner.step(step.snapshot, said)
        snapshots.append(step.snapshot)
    assert step.snapshot.record.ticket is not None and step.snapshot.saving.on_fallback
    return snapshots


async def test_every_snapshot_round_trips_through_the_token_exactly():
    for snapshot in await every_snapshot_of_a_conversation():
        token = encode(snapshot, SECRET, now=NOW)

        decoded = decode(token, SECRET, now=NOW)

        assert decoded == snapshot
        assert isinstance(decoded, SessionSnapshot)


def refused(token, secret=SECRET, now=NOW):
    with pytest.raises(InvalidSessionTokenError) as caught:
        decode(token, secret, now=now)
    return caught.value.reason


async def test_a_payload_swapped_under_the_signature_is_refused():
    first, *_, last = await every_snapshot_of_a_conversation()
    _, signature = encode(first, SECRET, now=NOW).split(".")
    forged_payload, _ = encode(last, SECRET, now=NOW).split(".")  # e.g. a finished ticket

    assert refused(f"{forged_payload}.{signature}") is TokenProblem.BAD_SIGNATURE


async def test_a_token_signed_with_another_secret_is_refused():
    first, *_ = await every_snapshot_of_a_conversation()

    token = encode(first, "someone-elses-secret", now=NOW)

    assert refused(token) is TokenProblem.BAD_SIGNATURE


@pytest.mark.parametrize(
    "mangle",
    [
        lambda token: token[: len(token) // 2],  # truncated: the signature is gone
        lambda token: "",
        lambda token: f"{token}.extra",
        lambda token: token.replace(".", ".é", 1),  # not ASCII
    ],
    ids=["truncated", "empty", "three_parts", "not_ascii"],
)
async def test_a_token_that_is_not_payload_dot_signature_is_refused(mangle):
    first, *_ = await every_snapshot_of_a_conversation()

    token = mangle(encode(first, SECRET, now=NOW))

    assert refused(token) is TokenProblem.BAD_FORMAT


async def test_a_token_older_than_an_hour_is_refused_as_expired():
    first, *_ = await every_snapshot_of_a_conversation()
    token = encode(first, SECRET, now=NOW)

    assert decode(token, SECRET, now=NOW + timedelta(hours=1)) == first  # still valid
    assert refused(token, now=NOW + timedelta(hours=1, seconds=1)) is TokenProblem.EXPIRED


def test_an_oversized_token_is_refused_before_anything_in_it_is_read():
    token = "x" * (MAX_TOKEN_CHARS + 1)  # would be bad_format if it were parsed

    assert MAX_TOKEN_CHARS == 256 * 1024
    assert refused(token) is TokenProblem.TOO_LARGE


async def test_a_snapshot_too_big_for_a_token_is_refused_when_signing():
    first, *_ = await every_snapshot_of_a_conversation()
    noise = secrets.token_hex(MAX_TOKEN_CHARS)  # random text barely compresses
    huge = first.model_copy(update={"record": first.record.model_copy(update={"language": noise})})

    with pytest.raises(InvalidSessionTokenError) as caught:
        encode(huge, SECRET, now=NOW)

    assert caught.value.reason is TokenProblem.TOO_LARGE


def signed(payload: str) -> str:
    """A token with this payload and a valid signature (the format is the contract)."""
    digest = hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).digest()
    return f"{payload}.{base64.urlsafe_b64encode(digest).rstrip(b'=').decode()}"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "payload",
    [
        "a",  # not base64
        b64(b"not compressed"),
        b64(zlib.compress(b"not json")),
        b64(zlib.compress(b'{"issued_at": "2026-12-06T12:00:00Z", "snapshot": {}}')),
    ],
    ids=["not_base64", "not_zlib", "not_json", "not_a_snapshot"],
)
def test_a_signed_payload_that_is_not_a_snapshot_is_refused(payload):
    assert refused(signed(payload)) is TokenProblem.BAD_PAYLOAD


@pytest.mark.parametrize("empty", ["", b""])
async def test_an_empty_secret_is_a_configuration_error_on_both_sides(empty):
    first, *_ = await every_snapshot_of_a_conversation()
    token = encode(first, SECRET, now=NOW)

    with pytest.raises(ValueError, match="secret"):
        encode(first, empty, now=NOW)
    with pytest.raises(ValueError, match="secret"):
        decode(token, empty, now=NOW)
