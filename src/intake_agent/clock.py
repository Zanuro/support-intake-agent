"""Clock and IdGenerator ports with system and deterministic implementations."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class IdGenerator(Protocol):
    def new_id(self) -> str: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class UuidIds:
    def new_id(self) -> str:
        return uuid.uuid4().hex


class FakeClock:
    """Starts at `start` and moves forward by `tick` on every reading: reproducible timestamps."""

    def __init__(self, start: datetime, tick: timedelta = timedelta(seconds=1)) -> None:
        self._next = start
        self._tick = tick

    def now(self) -> datetime:
        current = self._next
        self._next += self._tick
        return current


class SequentialIds:
    """Returns `<prefix>-1`, `<prefix>-2`, ...: reproducible ids."""

    def __init__(self, prefix: str = "id") -> None:
        self._prefix = prefix
        self._count = 0

    def new_id(self) -> str:
        self._count += 1
        return f"{self._prefix}-{self._count}"
