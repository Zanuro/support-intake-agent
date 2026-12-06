# Ticket correctness: urgency from the customer's words, category backstop, longer yes

## Parent PRD
../.prds/001-intake-agent-foundation.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Three ticket-correctness improvements from README → Potential improvements / Known issues, each
test-first, code owning the decision:
1. Urgency only from the customer's words: the extraction eval showed qwen3:8b storing an urgency
   nobody implied ("money back" → high). Accept a proposed urgency only when the customer's words so
   far carry an urgency or time-pressure cue; otherwise refuse it with a reason code and a hint so the
   agent asks.
2. A code backstop for an explicit category correction, mirroring TASK-025's urgency one.
3. A longer "yes" at the read-back: code submits a clear yes of any length the model left
   unsubmitted; optional values added with it are saved and confirmed in the closing line; a changed
   required field still gets a fresh read-back.

## Acceptance criteria
- [x] `check_urgency_heard` (pure, `domain/fields.py`): a level word / urgency synonym, or a deadline /
  time-pressure word (en/es/pt: today, tomorrow, this weekend, trip, right away, can't wait, hoy,
  mañana, viaje, amanhã, viagem…) anywhere in what the customer said so far; else `not_stated` with
  a hint (translated es/pt via the catalog)
- [x] `stated_category` (field named, exactly one non-negated category phrase from the synonym table,
  "not a damaged item" negates the whole phrase) and `_stated_correction` generalised to every
  stated value (`stated_values`: category, urgency, typed email); INFO `correction_saved_by_code`
  per field; confirming turns the model answered only
- [x] `IntakeState.confirmed_by_yes` / `changed_since_read_back`; `submit` refuses only a changed
  *required* field; `confirmed_by_reply` sends a short yes that names a value to the model; session
  submits after the model's turn when the yes stands (never on a busy / failed turn, never when the
  turn answered a knowledge question); closing line confirms an added email / name (en/es/pt)
- [x] Failing-first tests: domain (cue / no cue, refusal, translations), parser (10 positive, 7
  negative), state machine (9), session (category backstop 3, longer yes 8), closing line (4)
- [x] Extraction before/after and the six gate scenarios N=3 text before/after on local qwen3:8b;
  integration lane once
- [x] README: Progress, Key design decisions, Error handling, Known issues, Potential improvements,
  Evaluation results
- [x] `make check && make test` green locally **and** `make docker-test` green

## Notes
- Measured with Ollama shared by a parallel eval batch (sia-030): timings are slower than usual.
- Plain-yes path records nothing beyond the `confirmed` close; the longer-yes code submit does the
  same (no `errors[]` entry).
