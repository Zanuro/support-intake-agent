"""Aggregate usage counters of the web demo (TASK-033): per UTC day, no PII.

A request adds what it did to the day's counters (`RequestOutcome.counts`): conversations started
and finished (by status), customer turns, new `errors[]` entries (by stage and kind), model
fallbacks, refused requests (rate limited, bot check, …), recall hits, and degraded paths (a store
or Turnstile that failed open). Metric names are built from code-defined values only (statuses,
error stages and kinds, API error codes), never from customer text, ids or addresses.
`GET /api/stats` reads the last `STATS_DAYS` days back as `DayStats`.
"""

from collections import Counter as Tally
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Protocol

from pydantic import BaseModel

from intake_agent.domain.record import ConversationRecord, Speaker
from intake_agent.session import SessionSnapshot

STATS_DAYS = 14
MODEL_FALLBACK_KIND = "model_fallback"  # ProblemKind.MODEL_FALLBACK's errors[] kind
RATE_LIMITED_ERROR = "too_many_requests"  # the API's 429 error code

# Metric names; ":" separates a family from its code-defined key.
STARTED = "conversations_started"
FINISHED = "conversations_finished"
TURNS = "turns"
ERRORS = "errors"
MODEL_FALLBACKS = "model_fallbacks"
RATE_LIMITED = "rate_limited"
RECALL_HITS = "recall_hits"
REFUSED = "refused"
DEGRADED = "degraded"
_PLAIN = {STARTED, TURNS, MODEL_FALLBACKS, RATE_LIMITED, RECALL_HITS}
_FAMILIES = {FINISHED, ERRORS, REFUSED, DEGRADED}


class StatsStoreError(Exception):
    """The stats store failed; the message never holds a secret."""


class MetricCount(BaseModel):
    day: date
    metric: str
    count: int


class StatsStore(Protocol):
    async def add(self, day: date, counts: Mapping[str, int]) -> None:
        """Add `counts` to the day's counters. Raises StatsStoreError."""
        ...

    async def read(self, since: date) -> list[MetricCount]:
        """Every counter from `since` on, newest day first. Raises StatsStoreError."""
        ...


class InMemoryStatsStore:
    """This process's memory (tests)."""

    def __init__(self) -> None:
        self._counts: Tally[tuple[date, str]] = Tally()

    async def add(self, day: date, counts: Mapping[str, int]) -> None:
        for metric, count in counts.items():
            self._counts[(day, metric)] += count

    async def read(self, since: date) -> list[MetricCount]:
        rows = [
            MetricCount(day=day, metric=metric, count=count)
            for (day, metric), count in self._counts.items()
            if day >= since
        ]
        return sorted(rows, key=lambda r: (-r.day.toordinal(), r.metric))


def metric(family: str, key: str) -> str:
    return f"{family}:{key}"


class DayStats(BaseModel):
    """One day's aggregates, as `GET /api/stats` shows them."""

    day: date
    conversations_started: int = 0
    conversations_finished: dict[str, int] = {}  # by status: complete, incomplete, abandoned, …
    turns: int = 0  # customer turns
    errors: dict[str, int] = {}  # errors[] entries by "stage/kind", e.g. "llm/rate_limited"
    model_fallbacks: int = 0
    rate_limited: int = 0  # requests refused by the per-client limits (HTTP 429)
    recall_hits: int = 0  # conversations in which memory found an earlier contact
    refused: dict[str, int] = {}  # every refused request by API error code
    degraded: dict[str, int] = {}  # requests served on a fail-open path, by what failed


class StatsReport(BaseModel):
    enabled: bool
    days: list[DayStats] = []


def day_stats(rows: Sequence[MetricCount]) -> list[DayStats]:
    """Counter rows → one `DayStats` per day, newest first; unknown metric names are skipped."""
    days: dict[date, DayStats] = {}
    for row in rows:
        stats = days.setdefault(row.day, DayStats(day=row.day))
        family, _, key = row.metric.partition(":")
        if row.metric in _PLAIN:
            setattr(stats, row.metric, getattr(stats, row.metric) + row.count)
        elif family in _FAMILIES and key:
            field = "conversations_finished" if family == FINISHED else family
            counts: dict[str, int] = getattr(stats, field)
            counts[key.replace(":", "/")] = counts.get(key.replace(":", "/"), 0) + row.count
    return sorted(days.values(), key=lambda d: d.day, reverse=True)


def step_counts(before: SessionSnapshot | None, after: SessionSnapshot) -> Tally[str]:
    """What one conversation request did: `before` is the conversation as the token brought it
    (None for a start), `after` as the request leaves it."""
    counts: Tally[str] = Tally()
    old = before.record if before is not None else None
    record = after.record
    if old is None:
        counts[STARTED] += 1
    turns = _customer_turns(record) - (_customer_turns(old) if old is not None else 0)
    if turns > 0:
        counts[TURNS] += turns
    if after.state.closed and (before is None or not before.state.closed):
        counts[metric(FINISHED, str(record.status))] += 1
    counts.update(error_counts(new_errors(old, record)))
    if _contacts(record) and not _contacts(old):
        counts[RECALL_HITS] += 1
    return counts


def new_errors(old: ConversationRecord | None, record: ConversationRecord) -> list[tuple[str, str]]:
    """The (stage, kind) of the errors[] entries this request added."""
    seen = len(old.errors) if old is not None else 0
    return [(str(entry.stage), entry.kind) for entry in record.errors[seen:]]


def error_counts(errors: Sequence[tuple[str, str]]) -> Tally[str]:
    counts: Tally[str] = Tally()
    for stage, kind in errors:
        counts[metric(ERRORS, f"{stage}:{kind}")] += 1
        if kind == MODEL_FALLBACK_KIND:
            counts[MODEL_FALLBACKS] += 1
    return counts


def _customer_turns(record: ConversationRecord) -> int:
    return sum(1 for turn in record.turns if turn.role is Speaker.CUSTOMER)


def _contacts(record: ConversationRecord | None) -> bool:
    return record is not None and record.recall is not None and bool(record.recall.contacts)
