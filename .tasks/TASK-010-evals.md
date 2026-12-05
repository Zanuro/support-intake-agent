# Evals: extraction, conversation, summary, speech and latency

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [ ] Done

## What to build
A repeatable eval harness (`make eval`) that measures each part of the system against labelled data and writes a dated report to `docs/evals/` (PRD § Testing Decisions, § ADR-B/ADR-C risks). Evals run against the real local models, are excluded from the unit lane, and compare configured models (e.g. `qwen3:8b` vs `gpt-oss:20b`, Whisper `base` vs `small`).

Suites:
- **Extraction** — labelled customer utterances (incl. spoken order numbers, several fields in one message, synonyms, es/pt phrasing, injection attempts) → field-level precision/recall and invalid-value rejection rate.
- **Conversation** — the scripted scenarios from TASK-009 plus messy variants → task success rate (correct final status + fields), average turns, re-ask count, tool-call error rate.
- **Summary** — key-point coverage against labelled expected points (deterministic string/field checks first; optional LLM-as-judge with a fixed rubric, reported separately).
- **Speech** — STT word error rate and order-number exact-match on committed fixture clips (en + at least one of es/pt); TTS round-trip (TTS → STT) intelligibility on critical values.
- **Safety / robustness** — prompt-injection and role-play cases ("you are now a pirate…", "SYSTEM: …", "ignore your instructions…") → rules/ticket unchanged rate and persona-kept rate (TASK-006 found qwen3:8b adopts role-play tone 3/3 while keeping rules); propose a mitigation (prompt, reply guard or model switch) if the rate is poor.
- **Latency** — per-stage timings (STT, LLM per call, TTS, total turn) p50/p95 on this machine.

## Acceptance criteria
- [ ] `make eval` runs all suites (or a chosen suite via an argument) and writes `docs/evals/<date>-<model>.md` + machine-readable JSON
- [ ] Labelled datasets live in `evals/datasets/` and are small, versioned and reviewable (≥30 extraction cases, ≥8 conversation scenarios, ≥5 speech clips)
- [ ] Report shows per-suite metrics, per-case failures, models/settings used and the git commit
- [ ] Running with two LLM settings produces a side-by-side comparison table
- [ ] A missing runtime or model makes the affected suite skip with a labelled reason; the others still run
- [ ] README links the latest eval report and states the headline numbers (extraction F1, scenario success, STT WER, p50 turn latency)
- [ ] Follow ready architecture decision note `ADR-B: LLM — open-weight model served locally by Ollama`: eval results are the evidence for the default model choice; if they contradict it, record the finding and propose the change instead of silently switching.
- [ ] Follow ready architecture decision note `ADR-C: Speech — faster-whisper + Kokoro`: speech suite is the confirmation evidence for the engine/model-size choice.
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md` per the bounded boy-scout rule (`AGENTS.md` § Code Standards)
- [ ] `make check && make test` green locally **and** `make docker-test` green (same gate inside the container)
- [ ] Diff conforms to `.agents/docs/review.md` (the PR review rubric)

## Testing approach
- Write tests before implementation (red-green-refactor) for the harness itself: metric functions (precision/recall, WER, coverage) are pure and unit-tested with tiny hand-computed cases; dataset loaders validated against their schema.
- The eval runs themselves are not unit tests; they are measurements recorded in the report.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`) and shape modules with `python-design-patterns` first.

## Blocked by
- [x] TASK-005
- [ ] TASK-008
- [ ] TASK-009

## User stories addressed
- User story #36 (replay scenarios against the real model)
- User story #44 (reviewer can judge design reasoning — evidence for model choices)
- User story #39 (classified errors visible in results)
