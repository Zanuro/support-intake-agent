# End-of-conversation summary with key points

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
On every close (complete, incomplete, abandoned, failed) the summariser produces `{summary, key_points, customer_goal, next_action, generated_by}` using the summary model with a JSON-schema-constrained output (PRD § Modules, Summariser). If the model fails or times out, a deterministic summary built from the ticket/draft is stored with `generated_by: fallback` and the error is recorded; the final save always happens.

## Acceptance criteria
- [ ] Every closed record contains a summary with key points
- [ ] When the summary model fails, the record still saves with a fallback summary and an `errors[]` entry
- [ ] Summary output is validated against its schema; invalid output falls back
- [ ] Follow ready architecture decision note `ADR-B: LLM — open-weight model served locally by Ollama`: Ollama adapter behind the `ChatModel` port, model per job from settings (default `qwen3:8b`, thinking off for turns); no hosted-LLM SDK added. Evidence: `metadata.models` recorded; integration test passes against local Ollama or skips with a labelled reason.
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
- [x] TASK-004

## User stories addressed
- User story #28
