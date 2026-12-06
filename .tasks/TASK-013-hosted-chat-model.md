# Hosted chat model adapter (OpenAI-compatible)

## Parent PRD
../.prds/002-hosted-web-demo.md

## Status
- [x] Todo
- [ ] In Progress
- [ ] Done

## What to build
A second `ChatModel` adapter, `llm/openai_compatible.py`, for any OpenAI-compatible chat endpoint (default Groq). Settings: `INTAKE_LLM_PROVIDER` (`ollama` default | `openai_compatible`), `INTAKE_LLM_BASE_URL` (default `https://api.groq.com/openai/v1`), `INTAKE_LLM_API_KEY` (SecretStr), `INTAKE_LLM_MODEL` reused (`qwen/qwen3.8-27b` recommended for hosted), `INTAKE_LLM_REASONING_EFFORT` (default `none` when the model supports it). Wired in `factory.py` only; startup check (models endpoint) gives a labelled `Cannot start:` on bad key / unknown model / unreachable. Run the PRD scenarios on Groq and record the rate.

## Acceptance criteria
- [ ] `complete(messages, tools)` sends OpenAI-format messages + tools via `httpx.AsyncClient` and returns `ModelResponse` (text, tool calls with parsed JSON arguments; broken argument JSON handled like the Ollama adapter does)
- [ ] `complete_json(messages, schema)` uses `response_format` `json_schema` when supported, falling back to `json_object` + schema in the prompt; result validated by the existing summariser path
- [ ] Error mapping, each with a failing-first test using `httpx.MockTransport`: timeout → timeout; connect error → unavailable; 401/403 → a startup-labelled auth error (key never in the message); 404 / unknown model → model_not_found; 429 → new kind `rate_limited` (customer line asks to try again in a moment; Retry-After respected by the one retry if ≤ the retry budget); 5xx → unavailable; non-JSON / missing choices → bad_response
- [ ] Factory: provider switch, `make chat` works with `INTAKE_USE_FAKES=false INTAKE_LLM_PROVIDER=openai_compatible INTAKE_LLM_API_KEY=… INTAKE_LLM_MODEL=qwen/qwen3.8-27b`; `metadata.models.chat` records `groq:qwen/qwen3.8-27b`-style provider:model
- [ ] Integration test (marker `integration`, skipped with a label without `INTAKE_LLM_API_KEY`): one real tool-call turn and one summary call
- [ ] `make scenarios N=3 CHANNEL=text` on Groq: pass rate recorded in README (target ≥ the local 8B's rate); differences noted
- [ ] Follow ADR-H (PRD 002): only the composition root knows the adapter
- [ ] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed model output) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [ ] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale
- [ ] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [ ] `make check && make test` green locally **and** `make docker-test` green
- [ ] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: vendors behind ports with Fakes / `httpx.MockTransport`; real calls only in the `integration` marker, skipped with a label when the key is absent.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-012
