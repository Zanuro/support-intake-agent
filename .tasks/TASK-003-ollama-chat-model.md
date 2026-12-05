# Real local LLM: Ollama adapter, prompts and state brief

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
Replace the scripted model with a real one when `INTAKE_USE_FAKES=false` (PRD § ADR-B, § Error handling matrix rows for Ollama). Ollama `ChatModel` adapter with native tool calling and tool-input validation; versioned system prompt and per-turn state brief (valid fields, missing, last rejections, attempts left); startup checks that Ollama is reachable and the model is pulled, with an exact fix message otherwise. First integration test (marker `integration`) and a manual conversation run read as a developer. Measure tool-call reliability early; if poor, note it and propose the ADR-A two-step fallback.

## Acceptance criteria
- [ ] `INTAKE_USE_FAKES=false make chat` holds a natural conversation with the local model that fills the ticket via tool calls
- [ ] If Ollama is not running or the model is missing, the app exits with the exact command to fix it (no stack trace)
- [ ] Malformed tool-call JSON or unknown tool names are returned to the model as tool errors, never stored
- [ ] Prompt version and model ids are written to `metadata`
- [ ] Integration test: one tool-call round-trip against local Ollama passes, or skips with a labelled reason when Ollama is unavailable
- [ ] Follow ready architecture decision note `ADR-A: Conversation control`: code owns the ticket draft, phase and caps; the LLM changes fields only through tool calls that the domain validates before the reply is written. Evidence: no code path writes ticket fields except the domain `apply`; unit tests drive the agent with a scripted Fake model.
- [ ] Follow ready architecture decision note `ADR-B: LLM — open-weight model served locally by Ollama`: Ollama adapter behind the `ChatModel` port, model per job from settings (default `qwen3:8b`, thinking off for turns); no hosted-LLM SDK added. Evidence: `metadata.models` recorded; integration test passes against local Ollama or skips with a labelled reason.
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
- [ ] TASK-002

## User stories addressed
- User story #1
- User story #2
- User story #4
- User story #14
- User story #34
- User story #38
