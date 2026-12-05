# Full ticket schema, normalisers and field history

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
All ticket fields from PRD § Implementation Contract 2: `order_number` with spoken/loose normalisation ("n g one two three four five six", "ng 123456"), `category` and `urgency` enums with synonyms, verbatim `description`, optional `customer_name` / `contact_email`. Every proposed value yields an accepted/rejected `FieldEvent` with a machine reason code and a human hint; `missing_fields` and `draft` are stored. The `update_ticket` tool accepts several fields at once.

## Acceptance criteria
- [x] One customer message carrying several fields (order number + problem + urgency) fills all of them in one turn
- [x] Spoken and loosely formatted order numbers normalise to `NG-######`; invalid ones are rejected with a hint
- [x] Category/urgency synonyms map to the canonical English enum values; unknown values are rejected with the allowed list
- [x] Every proposal appears in `field_events` with accepted flag and reason code; the record lists `missing_fields`
- [x] Table-driven unit tests cover normalisers and validators
- [x] Follow ready architecture decision note `ADR-A: Conversation control`: code owns the ticket draft, phase and caps; the LLM changes fields only through tool calls that the domain validates before the reply is written. Evidence: no code path writes ticket fields except the domain `apply`; unit tests drive the agent with a scripted Fake model.
- [x] Follow ready architecture decision note `ADR-E: Persistence — one JSON record per conversation`: `ConversationRepository` port, JSON-file adapter with atomic replace after every turn, in-memory Fake, `schema_version` pinned by a schema test. Evidence: storage layer check of `data/conversations/<date>/<id>.json`.
- [x] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md` per the bounded boy-scout rule (`AGENTS.md` § Code Standards)
- [x] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [x] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [x] `make check && make test` green locally **and** `make docker-test` green (same gate inside the container)
- [x] Diff conforms to `.agents/docs/review.md` (the PR review rubric)

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Tests should fail for the business intent in the acceptance criteria, not for incidental implementation shape.
- Use deterministic tools for deterministic checks: file search, tests, typecheck, running the entry point, and inspecting persisted output as applicable.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`) and shape modules with `python-design-patterns` first.

## Blocked by
- [x] TASK-001

## User stories addressed
- User story #3
- User story #5
- User story #7
- User story #8
- User story #9
- User story #26
- User story #30
- User story #31
- User story #32
- User story #37
