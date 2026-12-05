# Conversation rules: read-back, corrections, caps and closes

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
Closing rules from PRD § Implementation Contract 4–6 and § Conversation flow: when all required fields are valid the phase becomes `confirming` and the agent reads the ticket back; `submit_ticket` is rejected unless complete and confirmed; on confirmation a `ticket_id` is generated and the record closes `complete`. Corrections return to `collecting`. Per-field re-ask cap, total turn cap and per-turn LLM-call cap lead to graceful `incomplete` closes with missing fields stated; `end_conversation` / "bye" closes `abandoned`.

## Acceptance criteria
- [ ] A correction after read-back ("actually it's NG-654321") replaces the value; the old value stays in field history
- [ ] Read-back uses customer-friendly wording ("a damaged item", "high urgency"), never raw enum values like `damaged_item`, and explicitly confirms inferred category/urgency; the agent never claims the ticket is created before `submit_ticket` succeeds
- [ ] `submit_ticket` before all required fields are valid or before confirmation is refused with a reason
- [ ] Confirmed conversations close `complete` with a `ticket_id` that the agent reads back (short and speakable, e.g. `TKT-7K4Q2M`; TASK-001 currently uses a 32-hex id from the IdGenerator)
- [ ] Hitting the re-ask or turn cap closes `incomplete` with `missing_fields` and a polite explanation; saying bye closes `abandoned`
- [ ] State-transition unit tests cover every arrow in the lifecycle diagram (`docs/architecture.md` § 4)
- [ ] Follow ready architecture decision note `ADR-A: Conversation control`: code owns the ticket draft, phase and caps; the LLM changes fields only through tool calls that the domain validates before the reply is written. Evidence: no code path writes ticket fields except the domain `apply`; unit tests drive the agent with a scripted Fake model.
- [ ] Follow ready architecture decision note `ADR-E: Persistence — one JSON record per conversation`: `ConversationRepository` port, JSON-file adapter with atomic replace after every turn, in-memory Fake, `schema_version` pinned by a schema test. Evidence: storage layer check of `data/conversations/<date>/<id>.json`.
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md` per the bounded boy-scout rule (`AGENTS.md` § Code Standards)
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [ ] `make check && make test` green locally **and** `make docker-test` green (same gate inside the container)
- [ ] Diff conforms to `.agents/docs/review.md` (the PR review rubric)

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Tests should fail for the business intent in the acceptance criteria, not for incidental implementation shape.
- Use deterministic tools for deterministic checks: file search, tests, typecheck, running the entry point, and inspecting persisted output as applicable.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`) and shape modules with `python-design-patterns` first.

## Blocked by
- [x] TASK-002

## User stories addressed
- User story #6
- User story #10
- User story #11
- User story #12
- User story #13
- User story #27
- User story #41
