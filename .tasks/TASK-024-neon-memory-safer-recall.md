# Memory on the live demo (Neon Postgres) + safer recall (finishing bonus B4)

## Parent PRD
../.prds/005-cross-session-memory.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The owner wants the web demo's memory in Postgres in their personal Vercel account. Vercel can't run a
database (no containers), so: Neon via the Vercel integration (owner accepted the terms and created it).
`PostgresMemoryStore` behind the existing `MemoryStore` port. And close the privacy gap TASK-023 left:
an order number alone must not read out what the earlier ticket was about.

## Acceptance criteria
- [x] `PostgresMemoryStore` (psycopg 3): table created on first use; one row per (hashed key, conversation); recall newest first per key; remember upserts and prunes beyond `keep` / older than `max_age` in one transaction; short connection per call, no prepared statements (Neon pooler)
- [x] Failures: unreachable / refused / timeout / SQL error → `MemoryUnavailableError` with class + SQLSTATE only (password never in a message); unreadable note → `MemoryBadDataError`; plain table names only
- [x] Settings: `INTAKE_MEMORY=postgres`; URL from `DATABASE_URL` / `POSTGRES_URL` / `INTAKE_MEMORY_DATABASE_URL`; missing URL or secret → labelled startup error / `/api/health` 503 naming it; timeout default 5 s
- [x] Safer recall: a note keeps its email as a hashed key; recall marks `email_matched`; unmatched → short catalog line (en/es/pt) with ticket + kind of problem, no issue line, issue left out of the brief; an email given later upgrades the contact without saying more
- [x] `make test-postgres` runs the store tests against Postgres in Docker; they skip in the hermetic lane
- [x] Live: `INTAKE_MEMORY=postgres` + `INTAKE_MEMORY_SECRET` on the project, deployed, a second conversation recalls the first
- [x] README: Progress row, Hosting section, Key design decisions, Error handling rows, Requirements coverage; SCOPE B4; architecture
- [x] `make check && make test` green locally **and** `make docker-test` green

## Testing approach
Red-green per criterion. Store tests against a real Postgres (Docker), failure tests without one; service, line, brief and session tests with the in-memory Fake.
