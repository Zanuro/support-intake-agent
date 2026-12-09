"""Clock and IdGenerator ports with system and deterministic implementations."""

import hashlib
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class IdGenerator(Protocol):
    def new_id(self) -> str: ...


class TicketIds(Protocol):
    """The ticket id of a conversation: one conversation files at most one ticket (TASK-074)."""

    def ticket_id(self, conversation_id: str) -> str: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class UuidIds:
    def new_id(self) -> str:
        return uuid.uuid4().hex


# No 0/O, 1/I/L (look alike), no S/Z/B (read as 5/2/8): safe to read aloud and to type back.
# No A/C/E/N/W/4 either: spelled out, speech recognition hears them as words ("a", "see",
# "and", "for") or as each other (E → A); 56/60 → 60/60 exact TTS→STT round trips (TASK-009).
SPEAKABLE_ALPHABET = "2356789DFGHJKMPQRTUVXY"
TICKET_ID_PREFIX = "TKT-"
TICKET_ID_LENGTH = 6  # 22**6 ≈ 113 million ids


class SpeakableTicketIds:
    """Ticket ids like `TKT-7K3Q2M`. Inject a seeded `random.Random` for reproducible ids."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng if rng is not None else random.SystemRandom()

    def new_id(self) -> str:
        chars = self._rng.choices(SPEAKABLE_ALPHABET, k=TICKET_ID_LENGTH)
        return TICKET_ID_PREFIX + "".join(chars)

    def ticket_id(self, conversation_id: str) -> str:
        """Derived from the conversation id, like the review reference: the web keeps no session
        state, so a replayed confirming request (a double-click, a retry) must file the same
        ticket the customer was told, not a new one (TASK-074)."""
        digest = int.from_bytes(
            hashlib.sha256(f"nimbus-ticket:{conversation_id}".encode()).digest()
        )
        chars = []
        for _ in range(TICKET_ID_LENGTH):
            digest, index = divmod(digest, len(SPEAKABLE_ALPHABET))
            chars.append(SPEAKABLE_ALPHABET[index])
        return TICKET_ID_PREFIX + "".join(chars)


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

    def ticket_id(self, conversation_id: str) -> str:  # tests: reproducible, in call order
        return self.new_id()
