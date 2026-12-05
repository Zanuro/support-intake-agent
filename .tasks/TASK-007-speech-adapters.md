# Speech adapters: faster-whisper STT and Kokoro TTS

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
`SpeechToText` and `TextToSpeech` ports with Fakes plus real adapters (PRD § ADR-C): faster-whisper returns text, detected language and confidence; Kokoro returns audio for a reply. Model size / voice from settings. A short committed fixture clip under `tests/fixtures/` drives the STT integration test.

## Acceptance criteria
- [x] STT turns the fixture clip into the expected text with language and confidence
- [x] TTS returns non-empty audio at the expected sample rate for a reply string
- [x] Empty or silent audio returns an empty transcript rather than an exception
- [x] Unit lane uses Fakes only; integration tests skip with a labelled reason when weights are unavailable
- [x] Follow ready architecture decision note `ADR-C: Speech — faster-whisper + Kokoro`: local open-source STT/TTS behind `SpeechToText` / `TextToSpeech` ports; model size and voice from settings. Evidence: integration tests on a committed fixture clip / non-empty audio.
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
- User story #16
- User story #17
- User story #34
