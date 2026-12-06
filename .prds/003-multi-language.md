# PRD 003 — Multi-language intake (en / es / pt), bonus B2

- Status: **ready for tasks** — owner brief 2026-12-06: English, Spanish and Portuguese; detect per
  turn, reply in the customer's language, voice in that language; field values stay canonical.
- Builds on PRD 001 (extension points: `record.language`, Whisper language per voice turn, Kokoro
  voice per language, es/pt synonyms) and PRD 002 (step-wise session; the web reads `record.language`).

## Problem Statement

A Spanish or Portuguese customer can talk to the bot today, but only half of it answers in their
language: the model has no reply-language rule, and every line code writes itself (greeting,
read-back, confirm question, closing lines, re-asks, apologies, "didn't catch that", saved-elsewhere
notes) is English. Text has no language detection at all; voice takes Whisper's guess for every turn,
so a short "ok" can flip the voice. The confirmation gate's yes / goodbye word lists only know a few
es/pt words ("isso mesmo", "pode enviar" are not a yes).

## Solution

1. **Language decision per customer turn (pure code).** A small deterministic detector (stopword and
   marker-word scoring, accent cues such as ñ / ã / ç; no new dependency) returns en / es / pt with a
   score, or "not sure". Voice prefers Whisper's detected language when the turn has a few words and
   the language is supported. **Sticky:** a turn that isn't clearly another language ("ok",
   "NG-123456", "sí") keeps the current language. `record.language` is the conversation's current
   (reply) language; each turn stores the language it was detected / written in (additive field).
2. **Model told the language late in the prompt.** The state brief gets a reply-language line just
   before the next step (Spanish / Portuguese only: English keeps the brief as measured); the line itself says to reply in that language and keep the description in
   the customer's own words (never translated) and field values canonical.
3. **Message catalog for code-written lines.** `agent/messages.py`: every customer-facing line code
   writes has en / es / pt text; a missing translation falls back to English and a test fails when any
   key lacks a language. Includes the customer wording of enum values for the read-back ("un artículo
   dañado, con urgencia alta"), field labels, fallback questions and hints. Guards that read model
   replies (premature "ticket created" claims, imitated read-backs, snake_case ids) learn es / pt.
4. **Canonical values.** Enums stay English, order numbers `NG-` + 6 digits, the description stays as
   the customer said it. es / pt synonyms for category and urgency grow where gaps show.
5. **Intent words.** `is_clear_yes` / `is_plain_yes` / `is_farewell` cover common es / pt answers
   ("sí, está bien", "isso mesmo", "tudo certo", "pode enviar", "adiós", "tchau", "hasta luego").
6. **Voice follows the decision.** The session passes the reply language with every reply; the voice
   channel speaks it with that language's Kokoro voice and says its own lines ("didn't catch that") in
   it. Spelled ids work in es / pt.
7. **Summary stays English** for the support team (prompt says so; the summary input names the
   conversation language). The record keeps the customer's language.

## User stories

1. As a Spanish-speaking customer, after the English greeting I write in Spanish and every reply,
   including the read-back and the closing line with my ticket number, is in Spanish.
2. As a Portuguese-speaking customer, the same in Portuguese, by text or by voice (Portuguese voice).
3. As a customer, answering "ok" or my order number does not switch the conversation to another language.
4. As a customer, "isso mesmo" / "sí, está bien" confirms the read-back; "tchau" / "adiós" ends the chat.
5. As the support team, the ticket holds English enums and the customer's own description, the summary
   is in English, and the record says which language the customer used (per turn and overall).
6. As a reviewer, I can run a Spanish conversation offline (`make chat`) and on the local model, and see
   measured es / pt scenario rates.

## Implementation contract

1. Language detection is pure and deterministic; an unsure turn never changes the language.
2. Supported languages: `en`, `es`, `pt`. Anything else (or unknown) keeps the current language; the
   first language is `en` (the greeting).
3. Every code-written customer line comes from the catalog in the conversation language; a key without
   a language falls back to English (never an exception in front of the customer) and a unit test
   fails for it.
4. Field values stay canonical whatever the language; the stored JSON stays schema v1 (`Turn.language`
   is additive, optional).
5. The confirmation gate is unchanged: code reads back, a clear yes (now in three languages) confirms.

## Error matrix (additions)

| Failure | Customer sees | Record |
|---|---|---|
| Language unclear for a turn (short / ids only / mixed) | reply in the current language | `turns[i].language` null; `record.language` unchanged |
| Whisper detects an unsupported language (e.g. fr) | reply in the current language | `turns[i].stt.language` = fr, `record.language` unchanged |
| A catalog key misses a language | the English line (test fails in CI first) | nothing |
| Model replies in the wrong language | its reply as is (not blocked); measured by the scenario check | — |
| Model claims "ticket creado / criado" | code's fallback reply in the customer's language | `errors[]` llm `premature_submit_claim` |

## ADR notes

- **K. Deterministic word-list detector over a language-ID library** (langdetect / fastText / lingua):
  three languages, short chat turns, no new dependency, testable; Whisper still decides for voice.
  Stickiness rather than per-turn switching, because short turns are where every detector guesses. Ready.
- **L. Code-written lines from one catalog keyed by language**, not model-translated: the read-back
  gates submission, so its wording stays code-owned in every language. Ready.
- **M. Summary in English** for the support team, with the customer's language recorded. Ready.

## Slices

- TASK-018 Multi-language (en / es / pt): detection + stickiness, catalog, prompt/brief line, intent
  words, synonyms, voice follows the decision, es / pt scenarios measured on the local model.
  Single-task PRD; broad-check is implicit.
