# Broad regression check for PRD 001 — Intake agent foundation and core conversation

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Final regression gate for the PRD. No new code. Run the full gate plus the cross-slice verification layers for every behavior the PRD touched, end to end through the real entry point.

## Acceptance criteria
- [x] `make check` passes clean (format + lint + typecheck, zero new ruff/ty warnings vs the PRD's base commit `d93558e`).
- [x] `make test` passes (full hermetic unit lane) and `make docker-test` passes.
- [x] `make test-integration` passes when Ollama / Whisper / Kokoro are available; otherwise a labelled skip.
- [x] Runtime verification passes for every scenario the PRD touched:
  - [x] Happy path (text) — `make chat`, all fields, confirm → `complete` record with ticket_id
  - [x] Invalid order number then valid — rejection reason spoken, valid value accepted
  - [x] Correction after read-back — new value stored, old one in field history
  - [x] Customer cannot give order number — `incomplete` with missing_fields
  - [x] Ctrl-C mid-conversation — `abandoned` record saved
  - [x] Model down (stop Ollama) — exact fix message at startup; mid-conversation apology + `failed` after N errors
  - [x] Voice happy path — `make voice`, spoken conversation → `complete` record with voice-turn metadata
- [x] Storage verification: records validate against schema v1 and hold the expected values.
- [x] Walk `.agents/docs/review.md` against `git diff d93558e..HEAD`; either zero items would be Blocking under that rubric, or any deferred items are listed in the closing commit body with a one-line reason.
- [x] `Verified:` block in the closing commit lists the gate result + every scenario's evidence consolidated in one place.
- [x] README **Progress**, **Key design decisions**, **System architecture overview**, **Potential improvements** and eval results are complete and match what shipped.
- [x] Any skipped verification layer is named with an accepted skip reason from `.agents/docs/task-verification-playbook.md`.

## Testing approach
No new tests. This task runs existing tests and existing verification rituals — see `.agents/docs/task-verification-playbook.md` for the layer-by-layer protocol.

## Blocked by
- [x] TASK-001
- [x] TASK-002
- [x] TASK-003
- [x] TASK-004
- [x] TASK-005
- [x] TASK-006
- [x] TASK-007
- [x] TASK-008
- [x] TASK-009
- [x] TASK-010
- [x] TASK-012

## User stories addressed
- User story #43 (one-command start for the reviewer) and the consolidated regression gate
