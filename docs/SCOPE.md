# Case scope — Intelligent Conversational Agent

Source: *Core Engineer Assignment* — [PDF + transcription](assignment/README.md). This file turns it into a checkable scope. Architecture is
**not** fixed here — each PRD picks it for its slice and records the choice as an ADR.

## 1. What the assignment grades

| Skill under test | Where it shows up in this repo |
|---|---|
| LLM integration + prompt engineering | Agent prompt(s), model choice per job, prompt tests |
| Data extraction + structured output | Ticket schema, validation, extraction from free speech |
| Conversation flow management | Asking for missing fields, corrections, confirmation, ending |
| Error handling + edge cases | Invalid input, vendor failures, silence/garbled STT, off-topic |
| Code quality + testing | TDD, Fake adapters, `make check && make test` green gate |
| System design + scalability | README architecture section, ADRs, "improvements" section |
| RAG (optional) | Knowledge-base answers during the interview |

## 2. Product framing (default — change in the first PRD if wanted)

**Fictional business:** *Nimbus Gear*, an online outdoor-equipment shop.
**Agent function:** customer-support intake. The agent interviews the customer, collects a ticket,
answers simple questions from the shop's knowledge base, confirms the ticket and closes.

### Fields to collect

| Field | Required | Validation (deterministic, in code — not by the LLM) |
|---|---|---|
| `order_number` | yes | Pattern `NG-` + 6 digits; normalise spoken forms ("n g one two three…") |
| `category` | yes | Enum: `shipping_delay`, `damaged_item`, `wrong_item`, `return_refund`, `billing`, `account`, `other` |
| `description` | yes | Non-empty, ≥ ~10 words or a clear specific problem; stored in the customer's words |
| `urgency` | yes | Enum `low` / `medium` / `high` / `critical`; inferred when obvious, confirmed with the customer |
| `customer_name` | optional | Free text |
| `contact_email` | optional | Email format |

Derived per conversation: `language`, `sentiment` / frustration level, `summary`, `key_points`.

## 3. Requirements checklist

### Core (must ship)

Status after PRD 001 (TASK-011): all core items shipped; where each is satisfied is mapped in
[Requirements coverage](evaluation-notes.md#requirements-coverage).

- [x] **C1 Natural conversation** — multi-turn dialogue, one question at a time, handles answers that
      carry several fields at once or arrive out of order.
- [x] **C2 Field collection** — all required fields above gathered before closing.
- [x] **C3 Extraction + validation** — structured output from the LLM, validated by a schema in code;
      invalid values are re-asked with a reason ("order numbers look like NG-123456").
- [x] **C4 Graceful errors** — invalid input, off-topic turns, empty/garbled STT, LLM/STT/TTS
      timeouts or errors → the user hears a sensible reply, nothing crashes, the failure is logged.
- [x] **C5 Context** — the agent remembers what was said; corrections ("actually it's NG-654321")
      overwrite the field.
- [x] **C6 JSON storage** — one record per conversation: transcript (turns + timestamps), extracted
      ticket, validation status, summary, metadata (models, language, duration).
- [x] **C7 Data validation** — the stored ticket passes the schema; incomplete conversations are
      stored with status `incomplete` and the missing fields listed.
- [x] **C8 Summary** — end-of-conversation summary with key points.
- [x] **C9 Python** implementation; proper error handling.
- [x] **C10 Voice** — STT for the customer's speech and TTS for the agent's replies.

### Bonus (in priority order — value to the grader ÷ effort)

- [x] **B1 Sentiment / frustration** — Explicit frustration, a complaint about repeating yourself, or repeated reminders in English, Spanish or Portuguese can trigger an offer of human review. A request or clear acceptance opens an operator review in the hosted demo.
- [x] **B2 Multi-language** — *(built in TASK-018, PRD 003: sticky per-turn language decision (word-list detector for text, Whisper for voice), reply language in the state brief, en/es/pt catalog for every code-written line, es/pt intent words + synonyms, voice in the decided language; summary stays English)* at least en / es / pt: detect, reply in the customer's language,
      TTS voice that speaks it. Field values stay canonical (enums in English).
- [x] **B3 RAG** — *(built in [PRD 004](../.prds/004-knowledge-base-rag.md) / TASK-019: 15 fictional articles, BM25 `KnowledgeBase` port, `search_knowledge_base` tool, `kb_lookups[]` in the record, `knowledge` eval suite)* small markdown knowledge base (shipping times, return policy, warranty, common
      issues) in `knowledge_base/`; agent answers questions mid-interview and cites the article.
- [x] **B4 Multi-turn memory across sessions** — *(built in [PRD 005](../.prds/005-cross-session-memory.md) / TASK-023: a small note per closed conversation under HMAC-hashed order number / email keys; recall triggered by code on the accepted identifier, a catalog line names the earlier ticket and asks "same issue or new?", same issue → `related_ticket_ids`; JSON files for the terminal, Neon Postgres on the live demo (TASK-024); an order number alone doesn't read out what the earlier ticket was about)* returning customer (by email or order number)
      gets their previous ticket recalled. Lowest priority.

### Deliverables

- [x] Git repo (this one, private on GitHub)
- [x] README: setup, architecture overview, key design decisions, potential improvements (+ evaluation results, requirements coverage)
- [x] [Demo videos](https://nimbus-intake-demo.vercel.app/demo/) covering 2–3 sample conversations (happy path, messy/invalid input + correction,
      a bonus: Spanish/Portuguese, frustrated customer, KB question)

## 4. Out of scope

Real order lookup / CRM / ticketing integration (mock at most), authentication, telephony (SIP/PSTN),
web UI beyond what the demo needs, horizontal scaling infrastructure (described in README, not
built), staffing a live help desk. The hosted demo supports an asynchronous human review queue.

## 5. Architecture options

To be decided in the first PRD (ADR in `docs/adr/`). Options worth weighing:

**Conversation control**
- *A. LLM-led with structured output* — each turn one LLM call returns `{reply, field updates,
  sentiment, language}`; code validates and tells the model what is still missing/invalid.
  Fewest moving parts, most natural dialogue.
- *B. Code-led state machine* — code decides the next field to ask; LLM only extracts and phrases.
  Most predictable, more rigid conversation.
- *C. Hybrid* — code owns state + validation + "done?" decision; LLM owns phrasing and extraction.
- *D. Graph framework (LangGraph)* — explicit nodes/edges + checkpointer; heavier, but the repo has
  the LangGraph skills if chosen.

**Voice channel**
- *Turn-based CLI* — push-to-talk mic capture → STT → agent → TTS → playback. Simplest to build
  and demo.
- *Streaming realtime* — LiveKit Agents / Pipecat with VAD and barge-in. Better demo, much more
  surface area.
- *Speech-to-speech model* — one realtime model; weakest control over extraction.

**Models** — owner decision (PRD 001): open-source and local. LLM via Ollama (Qwen3 8B default),
STT faster-whisper, TTS Kokoro. Hosted vendors stay possible later as extra adapters.

Whatever is chosen, external services sit behind a port with a Fake adapter so the unit lane stays
hermetic (see `.agents/docs/external-service-di-pattern.md`).

## 6. Risks / edge cases to design for

- STT mangles order numbers ("NG one two three…", "ending in 45") → normalise + read back.
- Customer gives several fields in one sentence, or none, or changes their mind.
- Customer asks questions instead of answering (KB / off-topic) → answer briefly, steer back
  (built in PRD 004: a question turn doesn't count as a re-ask).
- Customer refuses a field / doesn't know the order number → store `incomplete`, don't loop forever
  (cap re-asks per field).
- LLM returns invalid JSON / out-of-enum values → schema rejects, retry once, then fall back.
- Vendor timeouts → bounded retries, user-facing fallback line, conversation still saved.
- Prompt injection in customer text ("ignore your instructions…") → stays in the user role,
  never changes the schema or the stored ticket.
- PII (email, name) in logs → don't log raw transcripts at info level.

## 7. Suggested PRD sequence

PRD 1 is drafted: [`.prds/001-intake-agent-foundation.md`](../.prds/001-intake-agent-foundation.md) (text + voice core).

1. **Text intake core** — schema + validation, conversation loop, JSON storage, summary, text CLI.
   (Covers C1–C9; fixes the architecture.)
2. **Voice channel** — STT + TTS around the same core (C10).
3. **Sentiment + multi-language** (B1, B2).
4. **Knowledge-base RAG** (B3).
5. **README + demo** — architecture, decisions, improvements, recorded conversations.

Time budget from the brief: 4–6 h for core (PRDs 1–2), extra for bonus.
