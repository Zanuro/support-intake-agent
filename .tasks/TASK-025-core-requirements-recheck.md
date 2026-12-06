# Core requirements 1–3 re-check (and the gap it found)

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The owner asked to make sure the brief's core requirements 1 (Conversational Flow), 2 (Data
Extraction & Storage) and 3 (Technical Requirements) are all done. Re-run every bullet's evidence
end to end, map the brief's numbering to C1–C10 in README → Requirements coverage, and fix what the
re-run finds.

## Acceptance criteria
- [x] README coverage table has a Brief column (1 / 2 / 3 → C1–C10) and current evidence (1302+ tests, hosted LLM / STT / TTS)
- [x] Offline `make chat`: invalid order number re-asked with the format, off-topic answered, correction after the read-back applied, complete record; an abandoned conversation stored with `missing_fields`; both records validate against `ConversationRecord`
- [x] Integration lane on local models (qwen3:8b, faster-whisper, Kokoro) re-run
- [x] Gap found: voice `correction_after_read_back` stored the old urgency (model acknowledged "high, not medium" in prose). Fixed: `stated_urgency` (field named, one non-negated level, en/es/pt) + session backstop on confirming turns the model answered → validated update, fresh read-back, INFO `correction_saved_by_code`
- [x] Failing-first tests: parser (8 positive, 6 negative), session (saved by code / model saved it / vague left to the model); busy turns and the injection test unchanged
- [x] README: Progress, Key design decisions, Error handling row, Known issues updated
- [x] `make check && make test` green locally **and** `make docker-test` green
