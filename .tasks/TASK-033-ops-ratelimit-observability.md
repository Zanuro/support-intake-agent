# Shared rate limit, optional bot protection and observability for the live demo

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The public demo shares one Groq free-tier quota, but its per-client soft limit lived in each serverless
instance's memory, so it didn't hold across instances. Make the limit shared (in the Neon database memory
already uses), add an optional Cloudflare Turnstile check on conversation starts, and make the web path
observable: request ids, structured request logs, optional Sentry, and daily aggregate counters with a
small stats page. No new vendor, account or key; nothing deployed.

## Acceptance criteria
- [x] `RateLimitStore` port: in-memory adapter (tests, `make web`) and `PostgresRateLimitStore` in the memory database; fixed-window counters keyed by HMAC(client IP) with a server secret (never the IP); one table created on first use; one `INSERT … ON CONFLICT DO UPDATE … RETURNING count` statement that also prunes expired windows
- [x] Per-minute limit on conversation requests plus a per-client daily cap on conversation starts (`INTAKE_WEB_REQUESTS_PER_MINUTE`, `INTAKE_WEB_STARTS_PER_DAY`); over a limit → the existing 429 line with `Retry-After`
- [x] Fail-open: store error or > `INTAKE_RATE_LIMIT_TIMEOUT_S` (1.5 s) → WARNING, the per-instance limiter decides, the request goes on
- [x] `INTAKE_RATE_LIMIT_STORE=memory|postgres`, reusing the memory database URL settings; postgres without a URL → `/api/health` 503 naming it
- [x] Turnstile, off by default: both keys set → the page renders the widget, `/api/start` verifies the token with httpx and a short timeout; refused → 403 line; Turnstile outage → fail open with a WARNING; one key alone → `/api/health` 503
- [x] Structured logs: `X-Request-ID`, one summary line per API request (request id, route, status, duration, conversation id, model, fallback used, error kind), JSON with `INTAKE_LOG_FORMAT=json`, no customer text at INFO
- [x] Optional Sentry (`SENTRY_DSN`): PII collection off, `before_send` scrubbing message text, emails, order numbers and tokens; scrubber tests and an in-process transport test
- [x] Daily aggregate counters in Neon (`INTAKE_STATS=postgres`), fail-open, at `GET /api/stats` (14 days) and `public/stats.html` linked from the footer
- [x] `make test-postgres` extended (and `PG_CONTAINER` / `PG_PORT` overridable); added latency measured locally (p50/p95, N ≥ 50)
- [x] README: Progress row, Hosting (env vars, logs, owner steps for Turnstile and Sentry), Key design decisions, Error handling rows, Known issues, Potential improvements; architecture
- [x] `make check && make test` green locally **and** `make docker-test` green; `make test-e2e` green

## Testing approach
Red-green per criterion. Limiter, stats and observer behaviour with in-memory stores and the existing
`TestClient` + Fakes setup; stores that raise or hang for the fail-open paths; the Postgres adapters
against a throwaway Postgres in Docker (`make test-postgres`, skipped in the hermetic lane, failure tests
always run); Turnstile's siteverify on `httpx.MockTransport`; Sentry through an in-process transport;
Playwright with Cloudflare's widget script stubbed by route interception and `/api/stats` stubbed for the
page's states.

## Verified
- unit: `make check && make test` — 1427 passed, 14 skipped (baseline 1345 / 7)
- docker: `make docker-test` — 1427 passed, 14 skipped
- postgres: `make test-postgres PG_CONTAINER=intake-033-pg PG_PORT=55433` — 20 passed (memory 10, rate limit 4 + 2 failure tests, stats 3 + 1 failure test); 10 concurrent increments all counted
- e2e: `make test-e2e` — 42 passed (34 before: 4 Turnstile, 4 stats page)
- runtime: uvicorn with `INTAKE_LOG_FORMAT=json` → one JSON summary per request, `X-Request-ID` returned, a bad token logged as `error=invalid_session`, no message text
- latency (Docker Postgres 17 on macOS, a connection per call, two runs): rate-limit check p50 6.7–9.4 ms / p95 11.8 ms; stats write p50 7.0–7.7 / p95 9.0–13.7 ms; whole offline `/api/turn` p50 2.6–3.3 → 18.7–27.1 ms, p95 5.3–8.6 → 34.8–36.9 ms
Skipped: conversation, storage, voice — no conversation behaviour, record or audio code touched; real Turnstile / Sentry / Neon — no keys or accounts created (owner steps in README → Hosting)
