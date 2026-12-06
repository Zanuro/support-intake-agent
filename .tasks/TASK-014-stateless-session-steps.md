# Step-wise session + signed session token

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [x] Todo
- [ ] In Progress
- [ ] Done

## What to build
Split `SessionRunner.run` into reusable steps so one HTTP request can run one customer turn: `start()` → greeting + snapshot; `step(snapshot, utterance)` → replies + new snapshot (closed or not; at close the summary is generated and the final record is in the snapshot). `run(channel)` keeps its behaviour by composing them (all existing session tests unchanged and green). A `SessionSnapshot` (record + `IntakeState`, both pydantic) round-trips through `session_token.py`: JSON → zlib → base64url, HMAC-SHA256 with `INTAKE_SESSION_SECRET`, issued-at for expiry.

## Acceptance criteria
- [ ] `start` / `step` exist and `run` is built from them; every existing `test_session.py` test passes unchanged
- [ ] A conversation driven only through `step` with a fresh `SessionRunner` per turn (as serverless does) ends with the same record as `run` for the happy path, a correction and an incomplete close (Fakes)
- [ ] `IntakeState` + `ConversationRecord` round-trip through the token exactly (property: decode(encode(s)) == s)
- [ ] Tampered payload, wrong secret, truncated token, expired token (> 1 h, injected clock) and oversized token (> 256 KB) each raise a specific `InvalidSessionTokenError` with a reason; constant-time compare
- [ ] `step` on a closed snapshot is refused with a specific error (no second close, no new turns)
- [ ] Follow ADR-I (PRD 002)
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [ ] `make check && make test` green locally **and** `make docker-test` green
- [ ] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: vendors behind ports with Fakes / `httpx.MockTransport`; real calls only in the `integration` marker, skipped with a label when the key is absent.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-012
