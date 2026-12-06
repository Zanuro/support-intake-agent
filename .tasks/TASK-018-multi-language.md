# Multi-language intake (en / es / pt)

## Parent PRD
../.prds/003-multi-language.md

## Status
- [x] Todo
- [x] In Progress
- [x] Done

## What to build
A Spanish or Portuguese customer gets the whole conversation in their language after the English
greeting, by text or voice, while the ticket stays canonical (PRD 003 § Solution 1–7). A pure, sticky
language decision per customer turn (word-list detector for text, Whisper's language for voice) sets
`record.language`; the model is told the reply language in the state brief; every code-written line
comes from an en / es / pt catalog; the yes / goodbye checks and synonyms cover common es / pt words;
the voice speaks with the decided language; the summary stays English. es / pt scenarios measured on
the local model only.

## Acceptance criteria
- [x] `detect_language` returns en / es / pt for clear sentences and "not sure" for short or id-only
      turns ("ok", "NG-123456", "sí"); `next_language` is sticky; voice uses Whisper's supported
      language on turns with enough words; tests for each
- [x] `record.language` follows the conversation; each turn stores its language (`Turn.language`,
      additive, schema v1 unchanged); session tests for a Spanish and a Portuguese conversation
- [x] State brief names the reply language for es / pt (late, before the next step: reply in it,
      description never translated, values canonical); English brief and system prompt unchanged
      (an always-present rule regressed the English scenarios in an A/B, so it was narrowed)
- [x] Catalog `agent/messages.py`: greeting, read-back (enum wording per language), confirm question,
      closing lines for every close reason with the ticket id spelled, fallback questions + hints,
      apologies (model down, rate limited), voice "didn't catch that" lines, saved-elsewhere notes; a
      test fails when any key lacks en / es / pt; a missing entry falls back to English
- [x] Guards learn es / pt: premature "ticket created" claims, imitated read-backs, snake_case ids in
      model replies are worded per language
- [x] `is_clear_yes` / `is_plain_yes` / `is_farewell`: "sí, está bien", "isso mesmo", "tudo certo",
      "pode enviar", "adiós", "tchau", "hasta luego" (+ doubt words "pero", "espera", "mas") with tests
- [x] es / pt category and urgency synonyms extended (e.g. "llegó roto", "urgencia alta", "não chegou",
      "muito urgente") with tests
- [x] Voice: TTS voice and the channel's own lines follow the session's language decision (not the raw
      Whisper guess); spelled ids work in es / pt (round trip checked)
- [x] Summary stays English (prompt + conversation language in its input), documented
- [x] es / pt scenarios (`evals/datasets/scenarios_multilingual.json`, kept out of the integration
      gate per the flakiness policy) with an `expected.language` check; measured on qwen3:8b N=3 text
- [x] Follow ready ADR notes K (deterministic detector + stickiness), L (catalog, not model
      translation), M (English summary)
- [x] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [x] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale; SCOPE.md B2 ticked; requirements coverage B2 row; architecture note
- [x] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [x] `make check && make test` green locally **and** `make docker-test` green
- [x] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: Fakes for model and speech, no monkeypatching; real-model runs only in
  the scenario runner on the local Ollama model (never the hosted provider).
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-017

## User stories addressed
- PRD 003 user stories 1–6

## Outcome (2026-12-06)
- `domain/language.py` (detector, `turn_language`, sticky `next_language`), `agent/messages.py`
  (en/es/pt catalog + es/pt field and value words), language threaded through replies, state brief,
  agent, session, channels (`send(text, language)`), summariser input; `Turn.language` additive.
- es/pt intent words and synonyms; guards in three languages; `Expected.language` scenario check;
  `evals/datasets/scenarios_multilingual.json` (6 scenarios, outside the integration lane).
- Measured on local qwen3:8b only (README § Evaluation results): es/pt scenarios 16/18 runs (es 7/9, pt 9/9), N=3, text; English
  prompts kept byte-identical to main after an A/B caught a regression (English 17/18, integration 8/8).
- Deferred: inferring the category from an es/pt description (first batch 5/9 without a named
  category), a language-aware ticket-id alphabet for voice, the offline Fake's prose (llm/fake.py is
  being rewritten by TASK-015).
