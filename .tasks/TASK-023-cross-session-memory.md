# Memory across sessions (returning customers, bonus B4)

## Parent PRD
../.prds/005-cross-session-memory.md

## Status
- [ ] Todo
- [ ] In Progress
- [x] Done

## What to build
When a conversation closes, code remembers a small `MemoryEntry` (ticket id, date, status, category, urgency, a scrubbed one-line issue, language, missing fields) under HMAC-hashed keys for the accepted order number and contact email. When a later conversation accepts the same order number or email, code recalls it (no model call, no new tool), says a catalog line in the conversation language ("I see you contacted us on 5 December about a damaged item: ticket TKT-2H5MV2 … Is this about the same issue, or something new?"), tells the model in the state brief, and links the new record to the old ticket when the customer says it is the same issue. `MemoryStore` port with an in-memory Fake, JSON files (`data/memory/`, terminal) and Upstash Redis REST (web, off until the owner enables it). Memory failures never break a conversation.

## Acceptance criteria
- [x] Entry: built from a closed record only when an order number or email was accepted; issue line from the description (else the summary's first sentence), with order numbers, emails and the customer's name scrubbed, ≤ 80 chars; no name / email / order number anywhere in the entry
- [x] Keys: `field:normalised value` → HMAC-SHA256 hex with the memory secret; the same value always gives the same key, another secret another key
- [x] `CustomerMemory`: recall dedupes across keys, newest first, drops entries older than 30 days (injected clock) and this conversation's own; remember keeps at most 5 per key; store failures come back as problems, never raised
- [x] Adapters (each failing-first): `InMemoryMemoryStore` (Fake, `fail_with`), `JsonFileMemoryStore` (atomic write, unreadable file → bad data, OS error → unavailable), `UpstashMemoryStore` (httpx `MockTransport`: MGET / SET EX, bearer token, timeout / 5xx / 401 / error body → unavailable, bad JSON / shape → bad data, token never in a message)
- [x] Session: recall on the turn an order number / email is first accepted; on a hit the reply is the recall line + same-issue question (read-back turn: recall line before the read-back); no hit → reply unchanged; recall only with values the customer gave in this conversation
- [x] Session: the customer's answer is read by code (en / es / pt words) → same issue links `related_ticket_ids` + `previous_conversation_ids`; new / unclear → not linked; the answer turn isn't a re-ask
- [x] Session: remember at close (after the summary, before the final save); the second conversation recalls the first (step-wise path too)
- [x] Brief: a "Previous contact" line only when something was recalled (English brief otherwise byte-identical)
- [x] Catalog: recall lines, question and date words in en / es / pt
- [x] Record: additive `recall`, `related_ticket_ids`, `previous_conversation_ids` (schema v1)
- [x] Settings / factory: `INTAKE_MEMORY=off|files|upstash` (default off), `make chat` / `make voice` use files; upstash URL/token from `UPSTASH_REDIS_REST_*` or `KV_REST_API_*`; missing URL / token / secret → labelled startup error (terminal) / health problem (web); `/api/health` shows `memory`
- [x] Web page: when memory is on, the header says a short ticket note (not the conversation) is kept for 30 days to recognise returning customers
- [x] Scenarios: `earlier` conversations sharing one memory store per run; `recalled` / `linked` expectations; `returning_customer_same_order`, `returning_customer_new_issue`, `unknown_order_no_recall`; measured on the local model only (qwen3:8b, N=3, text)
- [x] Hosted provisioning checked for the personal Vercel scope only (free plan, no browser consent worked around); README → Hosting has the owner's enable steps
- [x] Error handling for this slice is complete: every failure path it introduces (bad input, vendor/runtime error, I/O error, malformed data) is caught with a specific exception type, turned into a sensible customer-facing line or a labelled startup message, recorded in `errors[]` where a conversation exists, and covered by a failing-first test — no bare `except`, no swallowed errors, no stack traces shown to the customer
- [x] README updated: the task's row in **Progress** is filled (what now works + how to try it), and any decision made or refined in this task is added to **Key design decisions** with a one-line rationale; Error handling rows, Hosting, Requirements coverage, `docs/SCOPE.md` B4, `docs/architecture.md` component diagram + record fields
- [x] Touched files pass the conformance checklist (`.agents/skills/python-design-patterns/SKILL.md` § Conformance checklist), or deferrals are logged to `.agents/refactor-backlog.md`
- [x] `make check && make test` green locally **and** `make docker-test` green
- [x] Diff conforms to `.agents/docs/review.md`

## Testing approach
- Write tests before implementation (red-green-refactor), one acceptance criterion at a time.
- Unit lane stays hermetic: session tests use `InMemoryMemoryStore` + `FakeClock`; the Upstash adapter is tested with `httpx.MockTransport`; files in `tmp_path`.
- Follow the `tdd` skill (`.agents/skills/tdd/SKILL.md`).

## Blocked by
- [x] TASK-019

## Outcome (2026-12-06)
- `memory/` package: `MemoryStore` port, `InMemoryMemoryStore` (Fake), `JsonFileMemoryStore` (`data/memory/`, terminal), `UpstashMemoryStore` (REST via httpx, web); `CustomerMemory` service (HMAC-SHA256 keys, 30-day window on an injected clock, 5 notes per key, failures returned as `MemoryProblem`, never raised). `domain/memory.py`: `MemoryEntry`, `memory_keys`, scrubbed `issue_line`.
- Session: recall on the turn a new order number / email is accepted (only those keys); a code-written catalog line (en/es/pt) names the earlier ticket and asks "same issue or new?"; `same_issue_answer` reads the reply; same → `related_ticket_ids` + `previous_conversation_ids`. Remember at close, after the summary. State brief unchanged byte for byte when nothing was recalled.
- Measured on qwen3:8b only (N=3, text): memory scenarios 12/12 (`returning_customer_same_order`, `returning_customer_new_issue`, `returning_after_unfinished`, `unknown_order_no_recall`, each 3/3; every earlier conversation passed too). Counterfactual (model writes the recall line from a tool result): 10/10 named the ticket and asked, but each repeated the order number and paraphrased the date → code-written line kept.
- Hosted: `vercel integration add upstash/upstash-kv --plan free --scope vlad-luzias-projects` stops at "Terms have not been accepted" → not worked around; web memory stays off (`/api/health` → `memory: off`); owner steps in README → Hosting.
- Deferred: pre-filling fields from the earlier ticket; email + order number as a two-factor check before naming a ticket; enabling hosted memory (owner). (The voice channel already spells the recall line's ticket id: `speakable()` covers every reply.)
- Integration lane (local qwen3:8b): 23 passed, 4 skipped, 1 failed → scenarios 7/8; `correction_after_read_back` text failed once with the known prose-only urgency correction (README Known issues; memory is off there, brief unchanged); rerun of that scenario N=3: 3/3.
