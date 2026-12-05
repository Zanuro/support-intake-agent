# Tracer bullet: text chat collects the order number and saves the record

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
Thinnest end-to-end path through the real entry point (PRD § Task Planning Notes slice 1, § Implementation Decisions). `make chat` starts a text conversation; a scripted Fake `ChatModel` (selected by `INTAKE_USE_FAKES=true`) asks for the order number and calls `update_ticket`; the ticket domain validates `order_number` (`NG-` + 6 digits) and returns accepted/rejected; the session runner saves a schema-v1 record to `data/conversations/<date>/<id>.json` after every turn. Establishes the package layout, `Settings`, the composition root, the Fake pattern, the `ScriptedChannel` for tests and the `make chat` target.

## Acceptance criteria
- [ ] Running `make chat` with Fakes lets a user type an order number and ends with a saved JSON record containing the transcript and the accepted `order_number`
- [ ] An invalid order number (e.g. `NG-12`) is rejected with a reason the agent's next reply uses, and is not stored in the ticket
- [ ] Session runner + `ScriptedChannel` + Fakes test asserts the stored record (status, ticket.order_number, turns) end to end
- [ ] Record carries `schema_version: "1"`, ids/timestamps come from injected `Clock`/`IdGenerator` (deterministic in tests)
- [ ] Follow ready architecture decision note `ADR-A: Conversation control`: code owns the ticket draft, phase and caps; the LLM changes fields only through tool calls that the domain validates before the reply is written. Evidence: no code path writes ticket fields except the domain `apply`; unit tests drive the agent with a scripted Fake model.
- [ ] Follow ready architecture decision note `ADR-E: Persistence — one JSON record per conversation`: `ConversationRepository` port, JSON-file adapter with atomic replace after every turn, in-memory Fake, `schema_version` pinned by a schema test. Evidence: storage layer check of `data/conversations/<date>/<id>.json`.
- [ ] Follow ready architecture decision note `ADR-F: No agent framework`: bounded manual tool loop on the `ChatModel` port; no LangGraph/LangChain dependency. Evidence: `pyproject.toml` has no agent framework; loop covered by Fake-model unit tests.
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
- None

## User stories addressed
- User story #25
- User story #33
- User story #35
- User story #37
