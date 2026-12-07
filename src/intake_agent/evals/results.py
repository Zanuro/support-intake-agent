"""What an eval run produces (data shapes only): per-suite metrics, tables and case failures,
and the run around them (models, settings, commit). Serialised as the report's JSON."""

from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from intake_agent.domain.record import ConversationRecord

UNAVAILABLE = "local model runtime unavailable — "  # the label of a skip (as in the scenarios)


class Unit(StrEnum):
    RATE = "rate"  # 0..1, shown as a percentage
    MS = "ms"
    SCORE = "score"  # 0..1 or a mean, shown with two decimals
    COUNT = "count"


class Metric(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str  # stable id, e.g. "micro_f1"; the comparison table matches on it
    label: str
    value: float | None  # None: nothing to measure (e.g. no case of that kind)
    unit: Unit
    detail: str = ""  # e.g. "26/30"


class Table(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    columns: list[str]
    rows: list[list[str]]


class CaseFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    case: str
    detail: str
    record: ConversationRecord | None = Field(default=None, exclude=True)
    record_path: str | None = None


class SuiteStatus(StrEnum):
    RAN = "ran"
    SKIPPED = "skipped"  # a runtime or model it needs is missing; `skip_reason` says which
    CRASHED = "crashed"  # the suite itself broke; `skip_reason` names the error


class SuiteResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    suite: str
    status: SuiteStatus = SuiteStatus.RAN
    skip_reason: str | None = None
    cases: int = 0
    metrics: list[Metric] = []
    tables: list[Table] = []
    failures: list[CaseFailure] = []
    notes: list[str] = []

    @classmethod
    def skipped(cls, suite: str, reason: str) -> "SuiteResult":
        return cls(suite=suite, status=SuiteStatus.SKIPPED, skip_reason=reason)

    @classmethod
    def unavailable(cls, suite: str, cause: object) -> "SuiteResult":
        """Skipped because a local runtime or model is missing (same label as the scenarios)."""
        return cls.skipped(suite, f"{UNAVAILABLE}{cause}")

    @classmethod
    def broke(cls, suite: str, error: Exception) -> "SuiteResult":
        return cls(suite=suite, status=SuiteStatus.CRASHED, skip_reason=crashed(error))

    def find(self, key: str) -> Metric | None:
        return next((m for m in self.metrics if m.key == key), None)

    def metric(self, key: str) -> Metric:
        """The metric with this key; KeyError when the suite has none."""
        found = self.find(key)
        if found is None:
            raise KeyError(f"{self.suite} has no metric {key!r}")
        return found


def crashed(error: Exception) -> str:
    """How a case that broke is reported (same wording as the scenario runner)."""
    return f"crashed: {type(error).__name__}: {error}"


class EvalRun(BaseModel):
    """One setting's run of the suites: what the dated report and its JSON hold."""

    model_config = ConfigDict(frozen=True)

    setting: str  # what this run is named after, e.g. the chat model "qwen3:8b"
    date: str  # ISO date of the run
    commit: str  # git commit the code was at ("-dirty" when there were local changes)
    machine: str
    duration_s: float
    settings: dict[str, str]  # models and options used
    suites: list[SuiteResult]

    def suite(self, name: str) -> SuiteResult | None:
        return next((s for s in self.suites if s.suite == name), None)


def share(key: str, label: str, hits: Sequence[bool]) -> Metric:
    """The share of cases where something held, as a rate with its fraction ("3/4")."""
    count = sum(hits)
    return Metric(
        key=key,
        label=label,
        value=count / len(hits) if hits else None,
        unit=Unit.RATE,
        detail=f"{count}/{len(hits)}",
    )
