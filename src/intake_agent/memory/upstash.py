"""Upstash Redis MemoryStore over its REST API (httpx, no SDK): the web demo's memory.

One key per hashed identifier holds the JSON list of notes, written with `SET … EX` so Redis drops a
key idle for the retention's maximum age. Reads are one `MGET`; writes are an `MGET` then one
pipeline of `SET`s. A short-lived client per call: serverless instances freeze between requests.
The token travels only in the `Authorization` header and is scrubbed from every message.
"""

from collections.abc import Sequence

import httpx
from pydantic import BaseModel, JsonValue, SecretStr, TypeAdapter, ValidationError

from intake_agent.domain.memory import MemoryEntry
from intake_agent.memory.entries import Retention, decode_notes, encode_notes, with_note
from intake_agent.memory.port import MemoryBadDataError, MemoryUnavailableError
from intake_agent.redaction import redact

DEFAULT_TIMEOUT_S = 2.0  # memory is a convenience: a slow store must not hold up the reply
PIPELINE_PATH = "/pipeline"


class _Reply(BaseModel):
    """One command's answer: `{"result": …}` or `{"error": "…"}`."""

    result: JsonValue = None
    error: str | None = None


_VALUES = TypeAdapter(list[str | None])
_PIPELINE = TypeAdapter(list[_Reply])


class UpstashMemoryStore:
    def __init__(
        self,
        url: str,
        token: SecretStr,
        *,
        retention: Retention | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._retention = retention or Retention()
        self._timeout_s = timeout_s
        self._transport = transport

    async def recall(self, keys: Sequence[str]) -> list[MemoryEntry]:
        if not keys:
            return []
        return [note for stored in await self._get(keys) for note in _notes(stored)]

    async def remember(self, entry: MemoryEntry, keys: Sequence[str]) -> None:
        if not keys:
            return
        expiry = str(int(self._retention.max_age.total_seconds()))
        commands: list[JsonValue] = []
        replaced = 0
        for key, stored in zip(keys, await self._get(keys), strict=True):
            try:
                notes = _notes(stored)
            except MemoryBadDataError:
                notes, replaced = [], replaced + 1
            value = encode_notes(with_note(notes, entry, self._retention))
            commands.append(["SET", key, value, "EX", expiry])
        answer = await self._post(PIPELINE_PATH, commands)
        try:
            replies = _PIPELINE.validate_python(answer)
        except ValidationError as exc:
            raise MemoryBadDataError("memory store answered SET with something else") from exc
        refused = [reply.error for reply in replies if reply.error is not None]
        if refused:
            raise MemoryUnavailableError(self._scrub(f"memory store refused a write: {refused[0]}"))
        if replaced:
            raise MemoryBadDataError(f"unreadable notes under {replaced} key(s) replaced")

    async def _get(self, keys: Sequence[str]) -> list[str | None]:
        answer = await self._post("", ["MGET", *keys])
        try:
            reply = _Reply.model_validate(answer)
            values = _VALUES.validate_python(reply.result)
        except ValidationError as exc:
            raise MemoryBadDataError("memory store answered MGET with something else") from exc
        if reply.error is not None:
            raise MemoryUnavailableError(self._scrub(f"memory store refused MGET: {reply.error}"))
        if len(values) != len(keys):
            raise MemoryBadDataError(f"memory store returned {len(values)} values for {len(keys)}")
        return values

    async def _post(self, path: str, body: JsonValue) -> JsonValue:
        headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        try:
            async with httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport) as c:
                response = await c.post(self._url + path, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise MemoryUnavailableError("memory store timed out") from exc
        except httpx.HTTPError as exc:
            message = f"memory store unreachable: {type(exc).__name__}"
            raise MemoryUnavailableError(message) from exc
        if response.status_code != httpx.codes.OK:
            detail = self._scrub(response.text[:200])
            message = f"memory store answered HTTP {response.status_code}: {detail}"
            raise MemoryUnavailableError(message)
        try:
            return response.json()
        except ValueError as exc:
            raise MemoryBadDataError(
                "memory store answered with something that isn't JSON"
            ) from exc

    def _scrub(self, text: str) -> str:
        return redact(text, self._token)


def _notes(stored: str | None) -> list[MemoryEntry]:
    return [] if stored is None else decode_notes(stored)
