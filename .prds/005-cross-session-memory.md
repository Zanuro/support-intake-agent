# PRD 005 — Memory across sessions (returning customers, bonus B4)

- Status: **ready for tasks** — scope set by the owner brief for TASK-023 (2026-12-06): remember a
  small note per closed conversation, recall it by code when the customer gives the same order
  number or email, link the new ticket to the old one when the customer says it is the same issue;
  local file store for the terminal, a hosted Redis store (Upstash REST) for the web demo, off by
  default on the web until the owner enables it.
- Builds on PRD 001 (extension point reserved: "`ConversationRepository` gains a lookup by order
  number / email later; the record already stores both fields in normalised form"), PRD 002
  (stateless web steps: the record travels in the signed token, so new record fields ride along) and
  PRD 003 (every code-written line in en / es / pt).

## Problem Statement

The brief's bonus asks for "multi-turn conversation memory". In-session context is already core
(C5: the agent remembers what was said and accepts corrections), so we read it as memory *across*
sessions (assignment reading note). Today every conversation starts blank: a customer who calls back
about the same broken tent pole gets a brand-new ticket with no link to the first one, the support
team has to find the earlier conversation by hand, and the customer has to explain everything again.

## Solution

1. **What is remembered — a note, not the transcript.** When a conversation closes and the customer
   gave an order number (and/or a contact email) that code accepted, code writes one small
   `MemoryEntry`: conversation id, closed_at, status + close reason, ticket id (if any), category,
   urgency, a one-line issue (the customer's description, or the summary's first sentence when there
   is none; order numbers, emails and the customer's name scrubbed; ≤ 80 characters), language, and
   the missing fields when incomplete. No name, no email, no transcript.
2. **Keyed by normalised identifiers, hashed.** Keys are `order_number:NG-123456` and
   `contact_email:dana@example.com` (the validated, normalised values), each turned into
   HMAC-SHA256 with a secret (`INTAKE_MEMORY_SECRET`, else `INTAKE_SESSION_SECRET`) before any store
   sees it: the store never holds a raw order number or email. At most 5 entries per key (newest
   first); entries older than 30 days are never recalled and are dropped on the next write (Redis
   also expires the key after 30 days idle). Clock injected.
3. **Recall triggered by code, not by the model.** On the turn code *accepts* an order number or
   email (it passed validation and the grounding check: the customer said it in this conversation),
   the session runner looks the keys up. Deterministic, no extra model call, no new tool (the model
   sees the same prompt and tools as before: nothing changes for conversations without a hit).
4. **Code says it, once.** On a hit, the turn's reply is code's recall line from the catalog
   (en / es / pt), e.g. *"I see you contacted us on 5 December about a damaged item: ticket
   TKT-2H5MV2, "the tent pole snapped". Is this about the same issue, or something new?"* (on a turn
   that ends in the read-back: the recall line before the read-back, no question). Only the ticket
   id, the date, the category and the short issue line are said; never a name or email.
5. **The model is told.** From then on the state brief carries a "Previous contact" line (date,
   ticket id, category, urgency, status, issue, and the customer's answer once given), so the model
   can answer "what was my old ticket about?" and won't ask again.
6. **Same issue → linked.** The customer's answer to the question is read by code (word lists in
   en / es / pt, like the clear-yes check): same issue → `related_ticket_ids` and
   `previous_conversation_ids` on the new record; something new → recalled but not linked; unclear
   → not linked. The answer turn doesn't count as a re-ask of the field being asked for.
7. **Port + adapters.** `MemoryStore` protocol (`recall(keys) -> list[MemoryEntry]`,
   `remember(entry, keys)`) with `InMemoryMemoryStore` (Fake), `JsonFileMemoryStore`
   (`data/memory/<hashed-key>.json`, atomic writes; `make chat` / `make voice`) and
   `UpstashMemoryStore` (Upstash Redis REST API over httpx, no SDK; MGET / SET … EX). A
   `CustomerMemory` service in front hashes keys, filters expired entries, drops this conversation's
   own entry and turns every store failure into a problem the runner records — it never raises.
8. **Settings + hosting.** `INTAKE_MEMORY=off|files|upstash` (default `off`: tests, evals, the demo
   recorder and the scenario lane stay blank-slate); `make chat` / `make voice` pass `files`. The web
   demo uses `upstash` only when the owner sets it; `/api/health` reports `memory: off|files|upstash`.
   Upstash credentials are read from `UPSTASH_REDIS_REST_URL`/`UPSTASH_REDIS_REST_TOKEN` or the
   Vercel integration's `KV_REST_API_URL`/`KV_REST_API_TOKEN`.

## User stories

1. As a returning customer, when I give the same order number as last time, the agent tells me it
   sees my earlier ticket (id, date, what it was about) and asks whether this is the same issue.
2. As a returning customer, when I say it's the same issue, the new ticket is linked to the old one;
   when I say it's something new, it isn't.
3. As a returning customer, I'm never told anything about an order number or email I didn't give in
   this conversation, and never someone else's name or email.
4. As a first-time customer, nothing changes: no extra question, no extra wait.
5. As the support team, the record shows which earlier contacts were recalled, the customer's answer,
   and the linked ticket / conversation ids.
6. As a customer, if the memory store is down or holds garbage, the conversation carries on exactly
   as it would without memory.
7. As the owner, the hosted store never holds a raw order number or email, keeps a note for 30 days
   at most, and the page tells visitors so when memory is on.
8. As the owner, I can enable memory on the web demo with one integration + two env vars, and see in
   `/api/health` whether it is on.

## Implementation contract

1. Only the composition roots (`factory.py`, `web/composition.py`) pick a memory adapter; the session
   runner gets an optional `CustomerMemory` (None = off). Agent, tools and system prompt unchanged.
2. Recall runs only for identifiers accepted by the domain in this conversation (the grounding check
   already requires the customer to have said them); it runs once per newly accepted value.
3. `CustomerMemory.recall` / `remember` never raise: a `MemoryStoreError` (unavailable / bad data)
   becomes an `errors[]` entry (stage `memory`, kind `memory_unavailable` / `memory_bad_data`,
   WARNING) and the conversation carries on without memory for that call.
4. Store keys are HMAC-SHA256 of `field:normalised value`; values are `MemoryEntry` JSON with no
   name, email or order number in them (the issue line is scrubbed).
5. The recall line, the same-issue question and the date words are catalog lines in en / es / pt.
6. Record additions are optional and additive (schema stays v1): `recall` (contacts recalled, the
   agent turn that asked, the customer's answer), `related_ticket_ids`, `previous_conversation_ids`.
7. The entry is written after the summary and before the final save, so a failure lands in the
   stored record.
8. Upstash calls: one short-lived `httpx.AsyncClient` per call (serverless), a 2 s timeout, the token
   only in the `Authorization` header and never in a message, log or record.

## Privacy

- **Minimum data.** The note holds a ticket id, date, status, category, urgency, ≤ 80-character
  issue line, language and missing field names. No transcript, name, email or order number.
- **Pseudonymous keys.** Keys are HMAC'd with a server secret: order numbers have only 10⁶ values,
  so an unkeyed hash would be reversible by brute force; with the secret it is not.
- **Grounded recall.** Code looks memory up only with values the customer said in this conversation
  (the existing `check_heard` rule), and says only the ticket id, date, category and issue line.
- **Retention.** 30 days (entry filter + Redis key TTL), at most 5 notes per key.
- **Known limit (demo).** An order number is weak proof of identity: anyone who knows it hears the
  earlier ticket's id and issue line. A real deployment would require the order number *and* the
  email on file to match before recalling (README → Potential improvements).
- **Web disclosure.** When memory is on, the page says a short ticket note (not the conversation) is
  kept for 30 days to recognise returning customers; the footer already says it is a fictional demo.

## Error matrix (additions)

| Failure | Customer sees | Record / response |
|---|---|---|
| Memory store unreachable / timeout / HTTP error on recall | the normal reply, no recall line | `errors[]` stage `memory`, kind `memory_unavailable` |
| Stored memory unreadable (bad JSON, wrong shape) on recall | the normal reply, no recall line | `errors[]` `memory` / `memory_bad_data` |
| Memory store fails on remember (at close) | the normal closing line | `errors[]` `memory` / `memory_unavailable` in the final save |
| Unreadable entries found on remember | the normal closing line | replaced by the new note; `errors[]` `memory` / `memory_bad_data` |
| `INTAKE_MEMORY=upstash` without URL / token / secret | terminal: `Cannot start: …` (exit 2); web: demo unavailable, `/api/health` names the setting | nothing written |
| Unclear answer to "same issue?" | the conversation carries on | `recall.same_issue = null`, nothing linked |

## ADR notes

- **M. Code-triggered recall, code-written recall line.** Recall is a deterministic lookup on a value
  code just accepted; the line is written by code like the read-back. No new tool and no prompt
  change, so conversations without a hit see byte-identical prompts (measured lesson from TASK-018 /
  TASK-019: any change to what a small model sees moves unrelated scenarios). The model gets the
  facts in the state brief only when there is a hit. Ready.
- **N. A note per conversation in a key-value store, hashed keys, TTL.** Not the transcript, not a
  vector store: the use case is "same order / same email", an exact-match lookup. Redis (Upstash, REST
  over HTTP: works from a serverless function, free tier) for the web; JSON files locally. Ready.
- **O. Failures degrade to "no memory".** Memory is a convenience; it never blocks or fails a turn.

## Slices

- TASK-023 Memory across sessions: entry + hashing + `CustomerMemory`, three adapters, session
  recall / remember / link, catalog lines, brief line, settings + factory + web flag + page note,
  scenarios with earlier conversations, README / docs.
- Deferred (README → Potential improvements): pre-filling fields from an incomplete earlier
  conversation after the customer confirms ("Shall I continue where we left off?"); requiring the
  email on file to match before recalling by order number.
