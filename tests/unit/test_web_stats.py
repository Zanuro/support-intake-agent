"""Aggregate usage counters (TASK-033): written at the end of each request (fail-open), read back
at `GET /api/stats` as per-day aggregates for the last 14 days. No PII: counts and code-defined
names only."""

import logging
from datetime import date

from intake_agent.clock import FakeClock
from intake_agent.llm import RateLimitedError
from intake_agent.llm.port import Fallback, ModelResponse
from intake_agent.memory import CustomerMemory, InMemoryMemoryStore
from intake_agent.web.stats import (
    DayStats,
    InMemoryStatsStore,
    MetricCount,
    StatsStoreError,
    day_stats,
)
from tests.unit.test_web_api import (
    DESCRIPTION,
    HAPPY_PATH,
    NOW,
    SECRET,
    Runners,
    client_for,
    converse,
    shared_limiter,
)

TODAY = NOW.date()


async def counts(store):
    return {row.metric: row.count for row in await store.read(TODAY)}


async def test_a_whole_conversation_is_counted_started_turns_and_finished_by_status():
    store = InMemoryStatsStore()
    client = client_for(stats=store)

    converse(client, HAPPY_PATH)

    assert await counts(store) == {
        "conversations_started": 1,
        "turns": len(HAPPY_PATH),
        "conversations_finished:complete": 1,
    }


async def test_an_ended_conversation_counts_as_finished_abandoned():
    store = InMemoryStatsStore()
    client = client_for(stats=store)
    token = converse(client, HAPPY_PATH[:1])[-1].json()["token"]

    client.post("/api/end", json={"token": token})

    assert (await counts(store))["conversations_finished:abandoned"] == 1


async def test_errors_fallbacks_and_rate_limited_requests_are_counted():
    store = InMemoryStatsStore()
    busy = RateLimitedError("HTTP 429: rate limit reached", retry_after_s=30)
    fallback = Fallback(model_id="groq:openai/gpt-oss-20b", reason="primary rate limited")
    runners = Runners([], [busy, busy], [ModelResponse(text="Thanks!", fallback=fallback)])
    client = client_for(runners, stats=store, limiter=shared_limiter(per_minute=3))
    token = client.post("/api/start").json()["token"]

    token = client.post("/api/turn", json={"token": token, "text": "NG-123456"}).json()["token"]
    client.post("/api/turn", json={"token": token, "text": "hello"})
    client.post("/api/turn", json={"token": token, "text": "again"})  # refused: 429

    found = await counts(store)
    assert found["errors:llm:rate_limited"] == 1
    assert found["errors:llm:model_fallback"] == 1 and found["model_fallbacks"] == 1
    assert found["rate_limited"] == 1 and found["refused:too_many_requests"] == 1
    assert found["turns"] == 2


async def test_a_returning_customer_found_by_memory_is_a_recall_hit():
    store = InMemoryStatsStore()
    memory = CustomerMemory(InMemoryMemoryStore(), secret=SECRET, clock=FakeClock(NOW))
    client = client_for(Runners(memory=memory), stats=store)
    converse(client, HAPPY_PATH)  # files a note under the order number
    assert "recall_hits" not in await counts(store)
    token = client.post("/api/start").json()["token"]

    client.post("/api/turn", json={"token": token, "text": "NG-123456"})

    assert (await counts(store))["recall_hits"] == 1


async def test_nothing_personal_is_ever_a_metric_name():
    store = InMemoryStatsStore()
    client = client_for(stats=store)

    converse(client, ["NG-12", *HAPPY_PATH, "my email is hiker@example.com"])

    names = " ".join((await counts(store)).keys())
    for personal in ["NG-12", "123456", "hiker", DESCRIPTION, "TKT-"]:
        assert personal not in names


class BrokenStats:
    async def add(self, day, counts):
        raise StatsStoreError("stats database failed: OperationalError")

    async def read(self, since):
        raise StatsStoreError("stats database failed: OperationalError")


def test_a_stats_write_that_fails_never_fails_the_request(caplog):
    caplog.set_level(logging.WARNING)
    client = client_for(stats=BrokenStats())

    response = client.post("/api/start")

    assert response.status_code == 200
    assert "stats write failed" in caplog.text


async def test_stats_are_served_as_daily_aggregates_of_the_last_14_days():
    store = InMemoryStatsStore()
    await store.add(date(2026, 11, 1), {"conversations_started": 9})  # older than 14 days
    client = client_for(stats=store)
    converse(client, HAPPY_PATH)

    response = client.get("/api/stats")

    assert response.status_code == 200
    assert "max-age=60" in response.headers["cache-control"]
    body = response.json()
    assert body["enabled"] is True
    assert [d["day"] for d in body["days"]] == [TODAY.isoformat()]
    today = body["days"][0]
    assert today["conversations_started"] == 1
    assert today["conversations_finished"] == {"complete": 1}
    assert today["turns"] == len(HAPPY_PATH)


def test_stats_say_they_are_off_when_no_store_is_set():
    body = client_for().get("/api/stats").json()

    assert body == {"enabled": False, "days": []}


def test_a_stats_store_that_fails_on_read_is_a_503_line():
    response = client_for(stats=BrokenStats()).get("/api/stats")

    assert response.status_code == 503
    assert response.json()["error"] == "stats_unavailable"
    assert "OperationalError" not in response.text


def test_counter_rows_become_one_day_each_newest_first():
    rows = [
        MetricCount(day=date(2026, 12, 5), metric="turns", count=4),
        MetricCount(day=date(2026, 12, 6), metric="conversations_started", count=2),
        MetricCount(day=date(2026, 12, 6), metric="conversations_finished:complete", count=1),
        MetricCount(day=date(2026, 12, 6), metric="errors:llm:rate_limited", count=3),
        MetricCount(day=date(2026, 12, 6), metric="degraded:rate_limit_store", count=1),
        MetricCount(day=date(2026, 12, 6), metric="something_unknown", count=7),
    ]

    days = day_stats(rows)

    assert days == [
        DayStats(
            day=date(2026, 12, 6),
            conversations_started=2,
            conversations_finished={"complete": 1},
            errors={"llm/rate_limited": 3},
            degraded={"rate_limit_store": 1},
        ),
        DayStats(day=date(2026, 12, 5), turns=4),
    ]


async def test_the_in_memory_store_adds_up_per_day_and_metric():
    store = InMemoryStatsStore()
    await store.add(TODAY, {"turns": 1})
    await store.add(TODAY, {"turns": 2, "conversations_started": 1})

    assert await counts(store) == {"turns": 3, "conversations_started": 1}
