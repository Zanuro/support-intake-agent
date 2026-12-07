# Language, multi-turn, memory and knowledge evals (measurement task)

## Parent PRD
../.prds/003-multi-language.md (language), ../.prds/004-knowledge-base.md (knowledge),
../.prds/005-cross-session-memory.md (memory)

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
Measure how the agent does in Spanish and Portuguese next to English, then (scope addition from the
owner) how it holds long conversations, what memory says across sessions, and how well it answers
from the knowledge base. Measurement only: no product change; weaknesses go to README → Known issues
and Potential improvements with a proposed fix and size. Local qwen3:8b via Ollama only, N=3.

## Acceptance criteria
- [x] Suite `language` (`make eval SUITE=language`, part of `make eval`), every part per language with N:
  detection (84 labelled turns, pure code: accuracy, confusion matrix, clear misses), extraction by
  language (16 es + 16 pt first turns next to 35 en: P/R/F1, invalid kept out), reply language through
  the real factory (agent turns in the customer's language, read-back, closing, spec pass at N=3),
  knowledge in es/pt (6 + 6: searched, right article, answer in language, title, no invented number),
  summaries of es/pt records (English, required facts), `say` clips (WER, language id) generated at
  run time
- [x] Suite `multiturn`: 8 conversations of 9–11 customer turns (4 en, 2 es, 2 pt): field accuracy,
  corrections applied, accepted fields asked again, turns to completion, `correction_saved_by_code`
- [x] Suite `memory`: `scenarios_memory.json` measured and extended 4 → 10 (matching email, order only,
  other email, same email + other order, es / pt): recall precision / recall, linking, leak rates
- [x] Knowledge suite extended: 71 tagged questions (paraphrase, multi, near-miss, unanswerable, es, pt;
  hit@1 / hit@3 / MRR), 9 conversations (unanswerable, while confirming): refusal, read-back kept,
  ticket unchanged
- [x] Reports in docs/evals/ (2026-12-06), full `make eval` refreshed (RUNS=3, `--no-voice`)
- [x] README → Evaluation results, Known issues, Potential improvements (ranked, with sizes)
- [x] `make check && make test` green locally **and** `make docker-test` green

## Testing approach
Red-green for every pure part (detection verdicts, per-language tables, reply-language and knowledge
judges, re-ask detector, memory verdicts and metrics, MRR / multi-article hits, refusal); each runner
tested offline through the real session with the Fakes, and with Ollama down (labelled notes / skips).
Model numbers come from `make eval` on local qwen3:8b only.
