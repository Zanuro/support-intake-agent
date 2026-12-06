# Model fallback on quota: a second open model when the first is rate limited

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
The public demo runs `qwen/qwen3.8-27b` on Groq's free tier: ~7–8k input tokens/min and 200 000 tokens/day per model. On 2026-12-06 the daily cap ran out and the site could only apologise. Owner decision (2026-12-06): when the primary model is rate limited, fall back to a second open-weight model with its own quota, `openai/gpt-oss-20b`; only when that one is rate limited too does the customer get the existing "Sorry, I'm getting a lot of requests right now, please try again in a moment." (unchanged, the final fallback).

A `FallbackChatModel` (`llm/fallback.py`) implements the `ChatModel` / `StructuredChatModel` ports over an ordered list of models. A call goes to the first model not known to be over its daily cap; a `RateLimitedError` moves it to the next model at once (no waiting). A daily-cap 429 (tokens/requests per day, `TPD`/`RPD`, or a Retry-After over a minute) marks that model capped until its Retry-After (default 10 min) in a process-wide book with an injected clock, so later calls skip it; a per-minute 429 doesn't. Other errors (timeout, unavailable, auth, bad response) are not failed over. Every model rate limited (or capped) → the last `RateLimitedError` → the existing apology + `model_busy`.

## Acceptance criteria
- [x] `FallbackChatModel`: first model answers → unchanged response; primary 429 → next model at once, no sleep (failing-first)
- [x] Daily-cap 429 marks the model capped until Retry-After (or 10 min); later calls skip it until then; a per-minute 429 doesn't mark it; injected clock (failing-first)
- [x] Non-429 errors are raised, not failed over; every model 429 (or capped) → the last `RateLimitedError` (failing-first)
- [x] `complete_json` follows the same chain (failing-first)
- [x] Honest records: a response a fallback model gave says so (additive optional field on the port's response); the agent turn and the summary each add an `errors[]` INFO entry, kind `model_fallback`, stage `llm` ("answered by groq:openai/gpt-oss-20b (groq:qwen/qwen3.8-27b rate limited: daily cap)"); `metadata.models.chat` keeps naming the primary; schema v1 unchanged (failing-first)
- [x] Settings `INTAKE_LLM_FALLBACK_MODEL` (default empty = off) and `INTAKE_LLM_FALLBACK_REASONING_EFFORT` (default `low`; gpt-oss rejects `none`); one `OpenAICompatibleChatModel` per model sharing the client/key, built in the factory only; the summary model follows the same chain; startup check covers the fallback model (failing-first)
- [x] Web: `/api/health` and the page header name the fallback model too
- [x] gpt-oss checks: `reasoning` text next to tool calls is ignored by the adapter (test); `json_schema` response_format on Groq checked with one real call
- [x] Integration test (marker `integration`, labelled skip without the key): a Fake primary raising a daily-cap `RateLimitedError`, then the real `openai/gpt-oss-20b`
- [x] Vercel env vars set for production and preview (personal scope): `INTAKE_LLM_FALLBACK_MODEL=openai/gpt-oss-20b`, `INTAKE_LLM_FALLBACK_REASONING_EFFORT=low` (no deploy in this task)
- [x] Measured once, sparingly (gpt-oss-20b's 200k/day is the demo's only capacity today): the six core scenarios N=1 text with gpt-oss-20b as primary, tokens noted, stop past ~60k; one piped CLI conversation with a knowledge-base question; rate and differences in README
- [x] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [x] README updated: the task's row in **Progress** is filled (what now works + how to try it), **Key design decisions** (why fall back only on 429, why mark daily caps, why a second open model), **Error handling** rows, **Hosting** capacity; `docs/architecture.md` hosting diagram shows the fallback
- [x] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [x] `make check && make test` green locally **and** `make docker-test` green; `make test-integration` run once
- [x] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: scripted Fakes and `httpx.MockTransport`, a manual clock, no monkeypatching; real calls only in the `integration` marker, skipped with a label when the key is absent.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-013
- [x] TASK-020
- [x] TASK-021

## Outcome (2026-12-06)
- `llm/fallback.py` (`FallbackChatModel`, `DailyCaps`, `is_daily_cap`); `ModelResponse.fallback`;
  `complete_json` returns a `ModelResponse`; `errors[]` INFO `model_fallback`; settings
  `INTAKE_LLM_FALLBACK_MODEL` / `INTAKE_LLM_FALLBACK_REASONING_EFFORT`; health `chat_fallback_model`.
- Groq: gpt-oss-20b sends `reasoning` next to tool calls / JSON (ignored); strict `json_schema` works.
- gpt-oss-20b alone, six scenarios N=1 text: 5/6 (the miss was a per-minute 429), 40.9k tokens; a
  piped chat with a KB question: 18.3k tokens, KB answer lost to the 3-call cap.
- Vercel env vars set (production + preview, personal scope); not deployed.
