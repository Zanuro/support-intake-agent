# Scripted scenarios against the real model and committed samples

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
Scenario runner using `ScriptedChannel` that replays the six PRD § Testing Decisions scenarios (happy path, multi-field first turn, invalid order then valid, correction after read-back, refuses order number → incomplete, prompt injection) against the real local model in the integration lane, asserting on the stored record. Curate the resulting records into `docs/samples/` for the README and reviewers.

## Acceptance criteria
- [ ] `make test-integration` runs the six scenarios and asserts on stored records (status, fields, missing_fields)
- [ ] Scenario success rate for the configured model is printed so model choices can be compared
- [ ] Speakable ticket ids drop letters that speech recognition confuses with words (TASK-008 found `A` heard as "a": 10/12 ids exact); TTS→STT round trip of 20 random ids comes back exact ≥ 19/20
- [ ] At least two scenarios run through the voice channel in file-driven mode (`INTAKE_VOICE_INPUT_DIR`, clips generated with `say`) and assert on the stored record
- [ ] `docs/samples/` holds at least three representative records (complete, incomplete, correction)
- [ ] Follow ready architecture decision note `ADR-A: Conversation control`: code owns the ticket draft, phase and caps; the LLM changes fields only through tool calls that the domain validates before the reply is written. Evidence: no code path writes ticket fields except the domain `apply`; unit tests drive the agent with a scripted Fake model.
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
- [x] TASK-003
- [x] TASK-005
- [x] TASK-006

## User stories addressed
- User story #36
- User story #44
- User story #45
