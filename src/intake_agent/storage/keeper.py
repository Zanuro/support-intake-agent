"""RecordKeeper: saves one conversation's record after every turn, falling back to a second store.

PRD error matrix: a storage write error is recorded and the save is retried once to a fallback
store; from then on that conversation is saved there, so its record never splits across two places.
Each failure is recorded in the record's `errors[]` when saving goes from working to failing, not on
every turn. The record itself stays in memory whatever happens, so the caller can still use it.

A step-wise session (one turn per request) carries `SavingState` between turns, so a new keeper
picks up where the last one left off.
"""

from pydantic import BaseModel, ConfigDict

from intake_agent.clock import Clock
from intake_agent.domain.record import ConversationRecord, ErrorStage
from intake_agent.error_log import record_error
from intake_agent.storage.port import ConversationRepository, StorageError

WRITE_FAILED = "write_failed"
SAVED_TO_FALLBACK = "saved_to_fallback"
FALLBACK_WRITE_FAILED = "fallback_write_failed"


class SavingState(BaseModel):
    """Where one conversation's saves go and which failures its `errors[]` already holds."""

    model_config = ConfigDict(frozen=True)

    on_fallback: bool = False
    announced: bool = False  # the switch to the fallback is in `errors[]`
    failing: bool = False  # the latest save failed (and that failure is recorded)
    saved_to: str | None = None  # where the latest save landed; None if it failed


class RecordKeeper:
    def __init__(
        self,
        primary: ConversationRepository,
        fallback: ConversationRepository | None,
        clock: Clock,
        resume: SavingState | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._clock = clock
        resume = resume if resume is not None else SavingState()
        self._on_fallback = resume.on_fallback
        self._announced = resume.announced
        self._failing = resume.failing
        self.saved_to: str | None = resume.saved_to

    @property
    def state(self) -> SavingState:
        return SavingState(
            on_fallback=self._on_fallback,
            announced=self._announced,
            failing=self._failing,
            saved_to=self.saved_to,
        )

    @property
    def on_fallback(self) -> bool:
        return self._on_fallback

    async def save(self, record: ConversationRecord) -> None:
        """Save the record; a failure is recorded in its `errors[]` and never raised."""
        if not self._on_fallback:
            try:
                self.saved_to = await self._primary.save(record)
            except StorageError as exc:
                self._failed(record, WRITE_FAILED, str(exc))
                if self._fallback is None:
                    return
                self._on_fallback, self._failing = True, False
            else:
                self._failing = False
                return
        if self._fallback is not None:
            await self._save_to(self._fallback, record)

    async def _save_to(self, fallback: ConversationRepository, record: ConversationRecord) -> None:
        try:
            location = await fallback.save(record)
            if not self._announced:  # saved again so the stored copy says where it went
                self._announced = True
                self._record(record, SAVED_TO_FALLBACK, f"record saved to the fallback {location}")
                location = await fallback.save(record)
        except StorageError as exc:
            self._failed(record, FALLBACK_WRITE_FAILED, str(exc))
            return
        self.saved_to, self._failing = location, False

    def _failed(self, record: ConversationRecord, kind: str, message: str) -> None:
        self.saved_to = None
        if not self._failing:
            self._record(record, kind, message)
        self._failing = True

    def _record(self, record: ConversationRecord, kind: str, message: str) -> None:
        record_error(record, self._clock.now(), ErrorStage.STORAGE, kind, message)
