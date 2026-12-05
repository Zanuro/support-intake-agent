# Voice channel: push-to-talk terminal conversation

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
`VoiceChannel` around the same session runner (PRD § ADR-D): Enter to record / stop, STT → agent → TTS → playback, transcript printed alongside, `make voice` target. Voice turns store STT confidence, language and audio duration. Failure paths: empty/low-confidence STT → "sorry, I didn't catch that"; repeated STT failure offers typing; TTS failure prints the reply; missing audio device exits with a hint to use `make chat`. Critical values are read back clearly.

## Acceptance criteria
- [ ] `make voice` runs a full spoken conversation that ends in a saved record
- [ ] Unclear speech produces a re-prompt instead of a misunderstood value
- [ ] TTS or audio failures degrade to text without ending the conversation
- [ ] Voice-turn metadata (confidence, language, audio_ms) is stored
- [ ] Channel unit tests run with Fake AudioIO/STT/TTS; voice layer verified manually and noted in `Verified:`
- [ ] Follow ready architecture decision note `ADR-C: Speech — faster-whisper + Kokoro`: local open-source STT/TTS behind `SpeechToText` / `TextToSpeech` ports; model size and voice from settings. Evidence: integration tests on a committed fixture clip / non-empty audio.
- [ ] Follow ready architecture decision note `ADR-D: Voice interaction mode — turn-based terminal (push-to-talk)`: voice is a channel around the same session runner; channel code holds no agent logic. Evidence: `make voice` runs a full conversation.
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
- [ ] TASK-004
- [ ] TASK-007

## User stories addressed
- User story #15
- User story #16
- User story #17
- User story #18
- User story #19
- User story #20
- User story #21
