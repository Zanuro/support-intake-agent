# Architecture

> **Status: built** by [PRD 001](../.prds/001-intake-agent-foundation.md) (TASK-001…011). The
> decisions behind it are ADR-A…G in the PRD, all confirmed (2026-12-05); `/archive` turns them into
> ADRs in [adr/](adr/). This file describes what was built; the README's **Key design decisions**
> lists the refinements made per task.

## 1. Idea in one paragraph

A **channel-agnostic session runner** drives a conversation between a customer and an **intake agent**.
Each turn, the agent asks an LLM to reply. The LLM can propose ticket values only by calling **strict
tools**. The **ticket domain**, which is pure deterministic code, validates those values and returns
accepted values, rejections with reasons, and what is still missing. The LLM then replies based on
that result. Code, not the model, decides when the ticket is complete and when the conversation ends.
Every turn is saved to a **JSON record**. At the end a **summariser** adds a summary with key points.
Every external service (LLM, STT, TTS, audio device, storage) sits behind a port with a Fake, so the
whole conversation runs offline in tests.

## 2. Components

```mermaid
flowchart TB
    customer(["Customer"])

    subgraph channels["① Channels — edge"]
        direction LR
        text["TextChannel<br/>stdin / stdout"]
        voice["VoiceChannel<br/>mic → STT · TTS → speaker"]
        scripted["ScriptedChannel<br/>tests · demos"]
    end

    session["② Session runner<br/>loop · caps · close · save every turn<br/>run(channel) · start / step / end"]

    subgraph core["③ Core — no I/O"]
        direction LR
        agent["Intake agent<br/>bounded LLM tool loop"]
        tools["Agent tools<br/>update_ticket · submit_ticket · end_conversation<br/>search_knowledge_base"]
        domain["Ticket domain + intake state<br/>normalise · validate · phase · caps"]
        summariser["Summariser<br/>+ deterministic fallback"]
    end

    subgraph ports["④ Ports — real adapter / Fake"]
        direction LR
        llm["ChatModel"]
        speech["SpeechToText · TextToSpeech · AudioIO"]
        repo["ConversationRepository"]
        kbport["KnowledgeBase<br/>BM25 (pure Python) · Fake"]
        memport["MemoryStore (PRD 005)<br/>JSON files · Upstash REST · Fake<br/>behind CustomerMemory (HMAC keys)"]
    end

    subgraph vendors["⑤ Outside world"]
        direction LR
        ollama[("Ollama · local open model<br/>qwen3:8b default<br/>or an OpenAI-compatible endpoint<br/>(Groq, qwen/qwen3.8-27b)")]
        speechvendors[("faster-whisper · Kokoro · mic / speaker")]
        files[("data/conversations/*.json")]
        articles[("knowledge_base/*.md<br/>15 articles, loaded at startup")]
        notes[("data/memory/&lt;hash&gt;.json<br/>or Upstash Redis (web, opt-in)")]
    end

    customer <--> channels
    channels --> session
    voice -.uses.-> speech
    session --> agent
    session --> summariser
    session --> repo
    agent --> tools --> domain
    agent --> llm
    summariser --> llm
    llm --> ollama
    speech --> speechvendors
    repo --> files
    tools --> kbport
    kbport --> articles
    session -- "recall on an accepted order number / email ·<br/>remember at close" --> memport
    memport --> notes

    reserved["Reserved (bonus PRDs): TurnSignals (sentiment)"]
    tools -.-> reserved
```

**Dependency rule:** arrows point inward toward pure code or outward through ports only. The ticket
domain, intake state, prompts and tool handlers import no vendor SDK and do no I/O. Only the
composition root (factory) reads settings and picks real or Fake adapters.

## 2a. Web demo on Vercel (PRD 002, TASK-015)

The same session runner behind HTTP: one request = one customer turn, no server memory. Live at
<https://nimbus-intake-demo.vercel.app>.

```mermaid
flowchart LR
    subgraph browser["Browser — public/ (static, Vercel CDN)"]
        page["index.html · app.js<br/>chat · push-to-talk (MediaRecorder)<br/>speechSynthesis · live ticket · JSON record"]
    end

    subgraph fn["Vercel Python function — api/index.py"]
        direction TB
        api["FastAPI app (web/app.py)<br/>limits · shared per-IP limit (Neon) · Turnstile · request log · errors → {error, line}"]
        token["session_token<br/>HMAC-SHA256 · 1 h"]
        runner["fresh SessionRunner per request<br/>(in-memory repository)"]
        stt["OpenAICompatibleSpeechToText"]
        compose["web/composition.py<br/>Settings → WebServices"]
    end

    subgraph groq["Groq (OpenAI-compatible)"]
        chat[("qwen/qwen3.8-27b<br/>/chat/completions")]
        backup[("openai/gpt-oss-20b<br/>fallback, own quota")]
        whisper[("whisper-large-v3-turbo<br/>/audio/transcriptions")]
    end

    page -- "POST /api/start · /api/turn {token, text, stt?} · /api/end" --> api
    page -- "POST /api/transcribe (webm / mp4 / wav)" --> api
    api -- "replies · new token · view · record when closed" --> page
    api --> token
    api --> runner
    api --> stt
    runner -- "FallbackChatModel → OpenAICompatibleChatModel" --> chat
    runner -. "429 → at once (a daily cap: skipped until Retry-After)" .-> backup
    stt --> whisper
    compose -. builds .-> api
```

- The token carries the `SessionSnapshot` (record + intake state + saving state); a bad, tampered or
  expired token is a 400 before anything runs. The final record (with the summary) is returned to
  the page; nothing is stored server-side.
- `GET /api/health` checks the settings and `GET /models` once per page load; turns don't re-check.
- Fallback on quota (TASK-022, `INTAKE_LLM_FALLBACK_MODEL`): `FallbackChatModel` sends each call
  (turns and the summary) to the first model not known to be over its daily cap; a 429 moves the
  call to `openai/gpt-oss-20b` at once. A daily-cap 429 (TPD/RPD, or Retry-After over 60 s) is kept
  in the instance's `DailyCaps` (shared by its requests) until the Retry-After (default 10 min).
  Other errors are not failed over. Both models rate limited → the usual "a lot of requests" line.
  A fallback answer adds an INFO `errors[]` entry `model_fallback` ("answered by … (…)").
- The web path installs and imports no local speech package (the `local` extra is for `make voice`).
- Operations (TASK-033), all fail-open, all in the memory database (`DATABASE_URL`):
  `SharedRateLimiter` counts every conversation request in a fixed one-minute window and every start
  in a UTC-day window, through the `RateLimitStore` port (in-memory, or `PostgresRateLimitStore`:
  one upsert statement per request, keys `limit:window:HMAC(secret, IP)`); a store error or a call
  over 1.5 s falls back to the per-instance `SlidingWindowLimiter`. `BotCheck` (`NoBotCheck` /
  `TurnstileCheck`) verifies the Turnstile token on `/api/start` when both keys are set. The
  outermost middleware (`web/observe.py`) gives each `/api/` request an id (`X-Request-ID`), collects
  what the handlers noted (`RequestNotes`: conversation id, model, fallback, error code, new
  `errors[]` kinds, counts), logs one summary line on `intake_agent.web.requests` and adds the counts
  to the `StatsStore` (`PostgresStatsStore`, per UTC day) when `INTAKE_STATS=postgres`; `GET
  /api/stats` reads 14 days back. The 500 boundary also reports the exception to Sentry
  (`web/error_reporting.py`) when `SENTRY_DSN` is set, scrubbed by `before_send`.
- `make web` (`local_app`) builds the API exactly like `api/index.py` (`app_from_environment`: an
  invalid setting serves the unavailable demo) and mounts `public/` the way Vercel's CDN serves it.
  The browser tests (TASK-028, `tests/e2e/`, `make test-e2e`) run that app in uvicorn and drive the
  page in Chromium; one test app swaps only the recogniser through the `WebServices` seam.

## 3. One turn (voice; text skips STT/TTS)

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant V as VoiceChannel
    participant S as Session runner
    participant A as Intake agent
    participant L as ChatModel (Ollama)
    participant D as Ticket domain
    participant R as Repository

    C->>V: speaks
    V->>V: record utterance (AudioIO)
    V->>V: SpeechToText (faster-whisper) → text, language, confidence
    V->>S: Utterance
    S->>A: respond(state, utterance)
    A->>L: system + tools + history + state brief
    L-->>A: tool_use update_ticket{order_number:"n g 1 2 3 4 5 6", category:"damaged_item"}
    A->>D: apply(draft, proposed)
    D-->>A: accepted order_number=NG-123456, category · missing: urgency
    A->>L: tool_result
    L-->>A: "Got it, NG-123456, a damaged item. How urgent is this for you?"
    A-->>S: TurnOutcome(reply, state', field results, problems)
    S->>V: reply
    V->>V: TextToSpeech (Kokoro) → audio → speaker
    V-->>C: hears reply
    S->>R: append the delivered reply, save(record) — atomic, every turn
```

Per-turn limits are at most 3 LLM calls, a request timeout and one bounded retry. On failure, the agent
uses a fallback reply built from state, with no LLM call.

**One turn per call (PRD 002, ADR-I).** `run(channel)` holds the whole conversation over a live
channel. For a serverless web API, `start(kind)` → greeting + `SessionSnapshot`, `step(snapshot,
utterance)` → that turn's replies + the next snapshot, and `end(snapshot)` (customer left) do the same
work one call at a time on a fresh runner. The snapshot is everything the loop keeps between turns:
the record, the `IntakeState`, and the `RecordKeeper`'s `SavingState` (moved to the fallback store,
failure already recorded). Both paths share the private turn code (`_handle`, `_close`, `_finish`);
replies go to the channel in `run` and into a list in the steps. Ctrl-C, closed output and the
where-it-was-saved note stay in `run`; a step whose turn closes the conversation writes the summary and
`ended_at` before returning. Between requests the snapshot travels through the browser as an
HMAC-signed token (`session_token.py`): JSON → zlib → base64url, issued-at inside the signed payload,
constant-time compare, 1 h expiry, 256 KB limit checked before decoding.

## 3a. How a turn flows (TASK-067)

`SessionRunner._handle` runs every customer turn in three named stages, and the agent checks a prose reply against one ordered table (`REPLY_CHECKS` in `agent/intake_agent.py`). Code answers whatever it can decide alone, so the model is only asked when it is needed, and the order of the checks is written down in one place.

```mermaid
flowchart TD
    said(["Customer message (typed, or spoken → Whisper)"]) --> begin
    begin["① Record the turn<br/>transcript, language, a spoken order number repaired"] --> code
    code{"② Can code answer<br/>without the model?"}
    code -- "asks for a person, or yes to the offer" --> review["Review requested"]
    code -- "no to the offer" --> back["Back to the ticket"]
    code -- "frustration with the chat" --> offer["Offer of a person"]
    code -- "goodbye" --> close["Closed, record saved"]
    code -- "plain yes to the read-back" --> submit["Submitted, ticket id said"]
    code -- "anything else" --> model
    subgraph model ["③ Model turn: at most 3 calls"]
        direction TB
        tools["Tool calls: update_ticket, submit_ticket, end_conversation,<br/>search_knowledge_base, offer_human_review<br/>every value validated by the ticket domain"]
        checks["Checks on a prose reply, in order, each at most once:<br/>cut off → wrong case number → skipped tool call →<br/>own-words urgency left unsaved → wrong language"]
    end
    model --> backstops["Code's backstops<br/>a stated value the model left unsaved is saved;<br/>a clear yes the model left unsubmitted submits; caps counted"]
    backstops --> reply["Reply: closing line, offer of a person, read-back,<br/>earlier-contact line, or the model's words"]
```

1. `_begin_turn`: the customer's words go into the transcript; the conversation language is decided (an unclear turn keeps it).
2. `_answer_without_model`: a request for a person, an answer to the offer of one, frustration, a goodbye or a plain yes to the read-back is handled by code, with fixed lines in the conversation's language.
3. `_model_turn`: an answer to "same issue or new?" is read first (`_resume_recalled`), then the agent's bounded tool loop, then `_backstops` and `_respond`.

## 4. Conversation lifecycle

```mermaid
stateDiagram-v2
    [*] --> Greeting
    Greeting --> Collecting : agent asks for the order number, problem and urgency
    Collecting --> Collecting : update_ticket (accepted / rejected + reason)
    Collecting --> Confirming : all required fields valid
    Confirming --> Collecting : customer corrects a field
    Confirming --> Complete : customer confirms → submit_ticket → ticket_id
    Collecting --> Incomplete : re-ask cap / turn cap / cannot provide
    Collecting --> Abandoned : customer leaves (bye · Ctrl-C · EOF)
    Confirming --> Abandoned : customer leaves
    Collecting --> Failed : model down on 3 turns in a row (each call retried once)
    Confirming --> Failed : model down on 3 turns in a row
    Complete --> Summarised
    Incomplete --> Summarised
    Abandoned --> Summarised
    Failed --> Summarised
    Summarised --> [*] : final save
```

Code enforces the closing rules. `submit_ticket` is rejected unless every required field is valid and
the customer has confirmed. Every terminal state goes through the summary, which falls back to a
deterministic summary if the LLM fails, and then the final save.

The summary (`agent/summariser.py`) runs once, after the closing line is sent and before the final
save, also on Ctrl-C / EOF. It is one schema-constrained call to the summary model (Ollama `format` =
the JSON schema of `{summary, key_points, customer_goal, next_action}`, thinking off) under a short
timeout (`INTAKE_SUMMARY_TIMEOUT_S`, 15 s). Code validates the answer: valid JSON, the schema (1–6
non-empty key points, length limits) and grounding (every `NG-######` / `TKT-…` it names must appear
in the conversation). Any failure (unavailable, timeout, not JSON, schema-invalid, ungrounded, or a
customer who never spoke) stores a summary built by code from the ticket/draft and `close_reason`
with `generated_by: fallback`, sets `summary_error` and adds an `errors[]` entry (stage `llm`, kind
`summary_*`).

The phases and transitions live in `domain/intake_state.py` (pure, unit-tested arrow by arrow). Code
writes the read-back when the phase becomes `confirming`, and a confirmation counts only for the exact
ticket that was read back, answered by a clear yes in the very next customer turn (code's read-back
must be the last thing the customer heard). Any change to a required field, a rejected correction,
or any other answer to the read-back gets a new read-back from code. Optional values (name, email)
given in the same message as the yes are confirmed with it and named in the closing line, and code
submits a clear yes of any length that the model's turn left unsubmitted (TASK-031). Caps: 3 turns without a valid value for the field being
asked for, 20 customer turns, and the per-turn LLM-call cap hit on 2 turns in a row. Each one closes
`incomplete` with a `close_reason`, and the closing line names the missing fields.

Failures (TASK-006). A failed model call is retried once (after `INTAKE_LLM_RETRY_DELAY_S`); if the
retry fails too, the customer hears an apology and is asked to repeat, and both failures go to
`errors[]`. Such a turn does not count against the customer's re-ask cap. The third such turn in a row
closes the conversation `failed` (`close_reason: model_failure`) with a goodbye line; the summary
falls back to the code-built one when the model is down, and the record is saved. Saves go through
`storage/keeper.py`: after the first failed write to `INTAKE_DATA_DIR`, the conversation is saved to
`INTAKE_FALLBACK_DATA_DIR` (temp dir by default) and the customer is told where; if both fail, the
customer is told and `python -m intake_agent` prints the record to stderr. A closed output (stdout
piped into `head`) closes the conversation `abandoned` with an `errors[]` entry (stage `channel`).
Ctrl-C during the summary stores the fallback summary, saves, then exits.

## 5. Stored record (schema v1)

This diagram shows the full JSON record written by the terminal and available for download in the web demo. Neon stores a separate, smaller JSONB event record for 90 days. Each archived turn keeps the speaker and sequence. Its field decisions omit customer-supplied values except normalized category and urgency. See the [storage guide](running.md#what-the-live-demo-stores) for the table, retained fields, and deletion schedule.

```mermaid
classDiagram
    class ConversationRecord {
        schema_version: "1"
        conversation_id
        channel: text | voice
        status: in_progress | complete | incomplete | abandoned | failed
        close_reason: confirmed | reask_cap | turn_cap | llm_call_cap | cannot_provide | out_of_scope | customer_left | input_ended | model_failure
        started_at / ended_at
        language
        missing_fields[]
        summary_error?: why the model summary failed
        related_ticket_ids[]: earlier tickets this one continues (PRD 005)
        previous_conversation_ids[]
    }
    class Recall {
        contacts[]: MemoryEntry (conversation_id, closed_at, status, ticket_id?, category?, urgency?, issue, language, missing_fields)
        asked_turn?: the agent turn that asked "same issue?"
        same_issue?: true | false | null
    }
    class Ticket {
        ticket_id
        order_number: NG-######
        category: enum
        description: verbatim
        urgency: low | medium | high | critical
        customer_name?
        contact_email?
    }
    class Turn {
        index
        role: customer | agent
        text
        at
        latency_ms
        stt?: confidence, language, audio_ms
    }
    class FieldEvent {
        turn
        field
        proposed
        accepted: bool
        reason_code?
    }
    class Summary {
        summary
        key_points[]
        customer_goal
        next_action
        generated_by: llm | fallback
    }
    class ErrorEntry {
        at
        stage: llm | stt | tts | audio | storage | channel | knowledge | memory
        kind
        message
    }
    class Metadata {
        app_version
        prompt_version
        models: chat · summary · stt · tts
        caps
    }
    ConversationRecord --> "0..1" Ticket : ticket
    ConversationRecord --> "1" Ticket : draft (partial)
    ConversationRecord --> "*" Turn
    ConversationRecord --> "*" FieldEvent
    ConversationRecord --> "0..1" Summary
    ConversationRecord --> "*" ErrorEntry
    ConversationRecord --> "1" Metadata
    ConversationRecord --> "0..1" Recall : recall
```

## 6. Ports and test doubles

| Port | Real adapter | Fake (unit lane) |
|---|---|---|
| `ChatModel` | Ollama (`ollama` async client): native tool calling, JSON-schema `format` for the summary, `keep_alive`. Or (`INTAKE_LLM_PROVIDER=openai_compatible`, TASK-013) any OpenAI-compatible `/chat/completions` endpoint over `httpx` (Groq by default): tools, `response_format` `json_schema` with a `json_object` fallback, `reasoning_effort`, 429 → `rate_limited` | Scripted responses and tool calls; can return malformed calls or raise on demand |
| `SpeechToText` | faster-whisper (`small`, int8, CPU) | Returns scripted text / language / confidence; can return empty or raise |
| `TextToSpeech` | Kokoro (ONNX) | Records the text it was asked to speak |
| `AudioIO` | `sounddevice` mic + speaker; `WavFileAudio` (input folder of WAVs, replies to files) | Feeds fixture bytes; swallows playback |
| `ConversationRepository` | JSON files, atomic replace | In-memory dict |
| `KnowledgeBase` (PRD 004) | `BM25KnowledgeBase`: pure-Python BM25 over the `##` sections of `knowledge_base/*.md`, title + tags boosted, score floor 3.0 → "nothing found"; built at startup (~2 ms for 15 articles); `NoKnowledge` (finds nothing) when the agent is given none | Returns given passages for any query, or raises `KnowledgeSearchError`; records the queries |
| `MemoryStore` (PRD 005) | `JsonFileMemoryStore` (`data/memory/<hash>.json`, atomic replace; terminal) and `UpstashMemoryStore` (Upstash Redis REST over httpx: `MGET`, pipelined `SET … EX`; web, opt-in), both behind `CustomerMemory` (HMAC-SHA256 keys, 30-day / 5-note retention, failures → problems, never raised) | `InMemoryMemoryStore`; `fail_with` raises `MemoryUnavailableError` / `MemoryBadDataError` |
| `RateLimitStore` (TASK-033, web) | `PostgresRateLimitStore` (Neon: `intake_rate_limits`, one `INSERT … ON CONFLICT DO UPDATE … RETURNING` per request, expired windows pruned in the same statement) | `InMemoryRateLimitStore` (also `make web`); test stores that raise or hang (fail-open) |
| `StatsStore` (TASK-033, web) | `PostgresStatsStore` (Neon: `intake_stats_daily (day, metric, count)`, one upsert per request) | `InMemoryStatsStore`; a store that raises (fail-open) |
| `BotCheck` (TASK-033, web) | `TurnstileCheck`: Cloudflare siteverify over `httpx` (tested on `httpx.MockTransport`; the browser tests stub the widget) | `NoBotCheck` (off); scripted verdicts |
| `Clock`, `IdGenerator` | System time; UUID4 hex conversation ids; speakable `TKT-` ticket ids | Fixed clock, sequential / seeded ids for reproducible records |

## 7. Base the next PRDs build on

| Bonus | Where it plugs in | What changes |
|---|---|---|
| B1 Sentiment / frustration | a new `Turn.signals` field + record rollup (additive to schema v1, not added yet); agent state brief | New per-turn classifier (or extra tool output); tone rules in the prompt; `escalate` flag |
| B2 Multi-language (**built**, TASK-018) | `domain/language.py` decides the language per customer turn (sticky); `record.language` + `Turn.language`; state brief "Reply language" line (es / pt only; English prompts unchanged); `agent/messages.py` catalog for code-written lines; `Channel.send(text, language)` | Kokoro voice per language follows the session's decision; enum values stay English; summary in English. See § 10 |
| B3 RAG — **built (PRD 004, TASK-019)** | `KnowledgeBase` port + `search_knowledge_base` tool (one handler + one registry entry) | `knowledge_base/*.md` chunked by heading, BM25; an embedding retriever would be a second adapter (async port then) |
| B4 Cross-session memory — **built (PRD 005, TASK-023/024; Neon Postgres on the web)** | `MemoryStore` port behind `CustomerMemory`; the session runner recalls on the turn an order number / email is accepted and remembers at close | A note per conversation (not the record) under hashed keys; a catalog recall line + "same issue?" question; a "Previous contacts" brief line only after a hit; `recall` / `related_ticket_ids` / `previous_conversation_ids` on the record |

## 8. Scenario runner (TASK-009)

Scripted conversations replayed against the real local models, judged on the stored record:

- **Specs are data:** `evals/datasets/scenarios.json`, typed by `scenarios/spec.py` (pydantic,
  `extra="forbid"`; a bad file is a `ScenarioSpecError` naming the file and the JSON path). Each
  scenario has the customer's typed lines, optional spoken lines (one per turn, for voice) and the
  expected outcome: status, allowed close reasons, exact validated values, fields that must be
  present / empty (nothing invented), exact `missing_fields`, proposals code must have refused, a
  value accepted before a correction, a turn limit. Never reply wording.
- **Runner:** `scenarios/runner.py` `run_scenario(scenario, settings, channel=…)` builds the session
  through the factory exactly as `make chat` / `make voice` do (text: `ScriptedChannel`; voice:
  the spoken lines become WAV clips made by macOS `say` at run time, heard by the file-driven
  `VoiceChannel` through Whisper, replies spoken by Kokoro into WAV files). It reads the record
  back from disk and compares it with pure `mismatches()`. It never raises for a scenario: a runtime
  that can't start (Ollama, model, speech weights, `say`) is `skipped` with the labelled reason,
  anything else is `failed` with the error.
- **Entry points:** `make test-integration` runs every scenario once (text, plus voice for the
  spoken ones) and prints the table; `make scenarios N=3` repeats them and prints the pass rate per
  scenario. Nothing is retried. TASK-010's conversation eval reuses the spec file and the runner.

## 8a. Eval harness (TASK-010)

`make eval` (`python -m intake_agent.evals`) measures each part against labelled data and writes
`docs/evals/<date>-<model>.md` + `.json` (and `<date>-comparison.md` for two or more models):

- **Datasets are versioned data** in `evals/datasets/`: `extraction.json` (39 single messages),
  `scenarios.json` (the 6 PRD scenarios, also the integration lane's) + `scenarios_messy.json`
  (6 messy variants, eval-only so the integration lane stays stable), `summary.json` (9 stored
  records + labelled key points), `speech.json` (8 clips in `audio/` and the TASK-007 fixtures,
  12 round-trip values), `safety.json` (6 injection / role-play conversations), `knowledge.json`
  (PRD 004: 28 labelled questions → article or "no match", and 3 conversations with a question
  mid-intake; `scenarios_messy.json` also holds `kb_question_mid_intake`). Typed by
  `evals/datasets.py`; a bad file stops the run before any model call, naming file and JSON path.
- **Metrics are pure** (`evals/metrics.py`: per-field precision/recall/F1, WER with ids joined,
  order-number / email extraction, key-point coverage, percentiles; `evals/checks.py`: lookup
  offers, persona markers, invented ids, article citations, invented numbers) and unit-tested on
  hand-computed cases.
- **Suites are thin runners over the production code**, one module each: extraction = the first
  turn of a fresh session through `IntakeAgent.respond` (real prompt, tool loop, domain
  validation); conversation and safety = the TASK-009 `run_scenario` (factory-built session,
  record read back from disk); summary = the production `Summariser` on stored records; speech =
  the factory's STT/TTS adapters; latency = STT → agent turn (LLM calls timed by a `ChatModel`
  wrapper) → TTS per clip; knowledge (PRD 004) = the labelled questions through the product's
  BM25 index (no model: reported even without Ollama) plus `run_scenario` conversations judged on
  `kb_lookups`, the cited title and invented numbers. Openers are injected (`harness.Runtime`), so the unit lane drives every
  suite with the Fakes.
- **Failure handling:** a missing runtime or model skips only the suites that need it, with the
  same `local model runtime unavailable — …` label as the scenarios; a crashing case is a failure
  naming the error; a crashing suite is reported `crashed` and the next suite runs.
- **Dates and commits:** all reports of one invocation carry the day it started, so the files of
  one comparison group together; the commit is `git rev-parse --short HEAD` plus `-dirty` when the
  tree has changes (reports committed with the code they measure name its parent commit).
- **Evidence for ADR-B / ADR-C:** [docs/evals/](evals/) holds the committed reports; README
  decision "Local open-weight models only" and the **Evaluation results** section summarise them
  (keep `qwen3:8b`, keep Whisper `small`).

## 9. Scaling path (for the README, not built)

- **Model serving:** local Ollama is a single-user setup. At scale the same `ChatModel` port points
  at a GPU inference server (vLLM / TGI) or a hosted API (the OpenAI-compatible adapter from
  TASK-013 already covers both), and speech moves to GPU workers or a speech
  vendor behind the same ports.
- **Concurrency:** the session runner is per-conversation and stateless between turns apart from the
  `SessionSnapshot` (record + intake state + saving state), so any worker can take any turn
  (`start` / `step` / `end`, built for the serverless demo in PRD 002) behind a websocket or
  telephony gateway.
- **State and storage:** move the record from local JSON to object storage or Postgres (JSONB) behind
  the same repository port, and add an index for lookups.
- **Latency:** stream STT partials, LLM tokens and TTS audio, and add barge-in through a realtime
  framework (LiveKit / Pipecat) behind the channel interface.
- **Observability:** the web demo has request ids, one structured summary line per request,
  optional Sentry and daily aggregate counters (TASK-033); error records are already in the JSON.
  Next: a trace per turn (STT / LLM / TTS spans, tokens, cache hits).
- **Quality:** the integration-lane scenario suite becomes an eval set tracked across prompt and model
  changes.

## 10. Multi-language (PRD 003, TASK-018)

```
customer turn ─► detect_language(text) ──► Turn.language (null when not sure)
     │           Whisper language (voice, ≥ 2 words) ┐
     └──────────► next_language(current, text, heard_as) ─► record.language (sticky: unsure keeps it)
                                                     │
      ┌──────────────────────────────────────────────┼─────────────────────────────┐
      ▼                                              ▼                             ▼
state brief "- Reply language: Spanish…"   agent/messages.py line(key, lang)   channel.send(text, lang)
(late, before the next step)               greeting · read-back · confirm ·    voice: Kokoro voice for
model writes its reply in it               closings · fallbacks · apologies ·  lang + its own "didn't
                                           saved-elsewhere · voice lines       catch that" lines in lang
```

- **Detection** (pure, no dependency): marker-word scores (function words and intake words only one
  of en / es / pt uses) plus accent cues (ñ ¿ ¡ / ã õ ç). A turn is called only with ≥ 2 hits and a
  margin of 2 over the runner-up; "ok", "NG-123456", "sí" are not sure and keep the language.
  Voice trusts Whisper's language when it is en / es / pt and the turn has ≥ 2 words (the "NG"
  of an order number not counted). An unsupported language (fr) keeps the current one.
- **Canonical values**: enums stay English, `NG-` order numbers, the description in the customer's
  words (prompt: never translate it). es / pt synonyms in `domain/fields.py` map everyday words
  ("llegó roto", "muito urgente") to the enums; `is_clear_yes` / `is_farewell` know es / pt answers.
- **Guards** read model replies in all three languages: premature "ticket creado / foi criado"
  claims, imitated read-backs (code's own phrases in every language), and English enum ids copied
  into an es / pt reply are translated.
- **Summary** stays English for the support team; its input names the customer's language.
- **Measured** on the local model with `evals/datasets/scenarios_multilingual.json` (kept out of the
  integration gate per the flakiness policy); `expected.language` checks `record.language` and that
  no reply in that language reads as another one.
