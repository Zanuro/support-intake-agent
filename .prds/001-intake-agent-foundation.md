# PRD 001 — Intake agent foundation and core conversation (text + voice)

- Status: **ready for tasks** — all architecture decision notes confirmed by the owner (2026-12-05)
- Source brief: [`docs/assignment/`](../docs/assignment/README.md) · Scope checklist: [`docs/SCOPE.md`](../docs/SCOPE.md)
- Proposed architecture + diagrams: [`docs/architecture.md`](../docs/architecture.md)
- Covers: core requirements C1–C10 from SCOPE.md. Bonus features B1–B4 get their own PRDs; this PRD
  only reserves the extension points they need.

## Problem Statement

Nimbus Gear (a fictional online outdoor-equipment shop) receives support requests as unstructured
calls and chats. Agents then have to chase customers for the basics: which order, what went wrong, how
bad it is. Tickets arrive incomplete or with invalid order numbers, the same questions get asked twice,
and nobody has a reliable record of what the customer actually said.

From the customer's side: they want to explain their problem once, in their own words, by voice or
text, and leave knowing their issue is logged correctly.

From the reviewer's side (this is a graded case): the system must show sound LLM integration,
reliable structured extraction with validation, managed conversation flow, graceful failure handling,
tested code and a design that could scale.

## Solution

A Python conversational intake agent the customer can talk to in a terminal, by **text or voice**.

- The agent greets the customer, asks one thing at a time, and accepts answers in any order, including
  several fields in one sentence.
- Every value the customer gives is extracted by the LLM but **validated by code**. An invalid value
  is re-asked with a concrete reason. A correction replaces the earlier value.
- When all required fields are valid, the agent reads the ticket back, asks for confirmation, gives
  the customer a ticket reference and closes.
- If the customer cannot or will not provide a field, the agent stops pushing after a few attempts and
  closes the conversation as `incomplete`, stating what is missing.
- Every conversation is saved as one JSON record: transcript, extracted ticket, validation status,
  field history, end-of-conversation summary with key points, and metadata.
- Vendor failures (LLM, speech-to-text, text-to-speech) never crash the conversation: the customer
  hears a sensible line, the error is recorded, and the conversation is still saved.

## User Stories

### Customer — conversation

1. As a customer, I want the agent to greet me and tell me what it needs, so that I know what to have ready.
2. As a customer, I want to describe my problem in my own words first, so that I don't feel I'm filling a form.
3. As a customer, I want to give several details in one sentence ("order NG-123456 arrived broken, I need it by Friday"), so that I don't repeat myself.
4. As a customer, I want the agent to ask for only one missing thing at a time, so that the conversation is easy to follow by voice.
5. As a customer, I want the agent never to ask for something I already said, so that I feel heard.
6. As a customer, I want to correct a detail ("actually it's NG-654321"), so that the ticket ends up right.
7. As a customer, I want to be told why a value was not accepted and what a valid one looks like, so that I can fix it.
8. As a customer, I want to say my order number the way I'd say it aloud ("N G one two three four five six"), so that voice input works.
9. As a customer, I want the agent to infer the category and urgency from my description and just confirm them, so that I'm not asked obvious questions.
10. As a customer, I want the ticket read back before it is filed, so that I can catch mistakes.
11. As a customer, I want a ticket reference at the end, so that I can follow up.
12. As a customer, I want to be able to say I don't know my order number, so that I'm not stuck in a loop.
13. As a customer, I want to be able to stop at any time ("bye", Ctrl-C), so that I stay in control.
14. As a customer, I want a short, polite answer if I ask something off-topic, followed by a nudge back, so that the agent stays helpful without wandering.
15. As a customer, I want replies short enough to listen to, so that voice conversations don't drag.

### Customer — voice

16. As a voice customer, I want to talk instead of type, so that reporting a problem is quick.
17. As a voice customer, I want to hear the agent's replies spoken, so that I don't need to read the screen.
18. As a voice customer, I want the agent to tell me when it didn't catch what I said, so that I can repeat instead of being misunderstood.
19. As a voice customer, I want critical values (order number, email) read back clearly, so that transcription mistakes are caught.
20. As a voice customer, I want the conversation to continue in text on screen if the speech service fails, so that I can still finish.
21. As a voice customer, I want a clear cue for when to speak and when the agent is listening, so that turn-taking is obvious.

### Customer — failure and edge cases

22. As a customer, I want a polite "sorry, could you say that again?" if the system has a hiccup, so that I'm not left in silence.
23. As a customer, I want the agent to ignore attempts to make it break character or change its job, so that the service stays trustworthy.
24. As a customer, I want my conversation saved even if something fails midway, so that I don't have to start over with a human.

### Support team (consumer of the output)

25. As a support agent, I want each conversation stored as one JSON file, so that I can read or load it easily.
26. As a support agent, I want only validated values in the ticket, so that I can trust the order number and category.
27. As a support agent, I want incomplete conversations marked `incomplete` with the missing fields listed, so that I know who to call back.
28. As a support agent, I want a summary with key points, so that I understand the case in ten seconds.
29. As a support agent, I want the full transcript with timestamps, so that I can check what the customer actually said.
30. As a support agent, I want the history of each field (proposed, rejected with reason, corrected), so that I can see how the ticket was formed.
31. As a support agent, I want the description kept in the customer's own words, so that nothing is lost in paraphrase.
32. As a support agent, I want urgency on a fixed scale, so that I can prioritise the queue.

### Developer / maintainer

33. As a developer, I want to run the whole conversation offline with Fake adapters, so that tests are fast, free and deterministic.
34. As a developer, I want to swap the LLM, STT or TTS vendor by changing settings, so that vendor choice stays reversible.
35. As a developer, I want the conversation logic independent of the channel, so that text, voice and scripted tests all exercise the same code.
36. As a developer, I want a scripted conversation runner, so that I can replay scenarios against the real LLM and read the transcript.
37. As a developer, I want ticket fields and their validators in one place, so that adding a field is a local change.
38. As a developer, I want prompts versioned and recorded in the stored metadata, so that I can tell which prompt produced a ticket.
39. As a developer, I want vendor errors classified (timeout, rate limit, bad output, auth) and recorded, so that I can debug failures from the JSON alone.
40. As a developer, I want the stored record to carry a schema version, so that future changes don't break readers.
41. As a developer, I want hard caps on turns, re-asks and LLM calls per turn, so that a confused model can't loop or run up cost.
42. As a developer, I want PII kept out of info-level logs, so that logs are safe to share.

### Reviewer (the case grader)

43. As a reviewer, I want to start a conversation with one command after setup, so that I can try it in minutes.
44. As a reviewer, I want the README to explain the architecture and the key decisions, so that I can judge the design reasoning.
45. As a reviewer, I want sample conversation records committed, so that I can see the output without running anything.
46. As a reviewer, I want the extension points for RAG, sentiment, multi-language and memory visible, so that I can see the bonus features were designed for.

## Technical Context

- **Repo base exists, no feature code.** Python 3.12, `uv`, `ruff`, `ty`, `pytest` (+ `pytest-asyncio`,
  `asyncio_mode = auto`). Green gate is `make check && make test`. `make test-integration` runs tests
  marked `integration` against real vendors. CI runs check + unit tests on every push.
- **Package:** `src/intake_agent/` (only `__init__` today). Layout inside it is decided here.
- **Settings:** env vars with the `INTAKE_` prefix, see `.env.example`. `INTAKE_USE_FAKES=true`
  selects Fake adapters everywhere. No paid API keys are needed: all models run locally.
- **External-service pattern:** port (Protocol) + real adapter + Fake adapter + one factory that
  chooses by settings; constructor injection below the composition root; no monkeypatching
  (`.agents/docs/external-service-di-pattern.md`, `.agents/skills/python-design-patterns/`).
- **Runtime output:** `data/conversations/` is git-ignored. Curated samples go to `docs/samples/`.
- **Knowledge base folder** `knowledge_base/` exists (empty) for the later RAG PRD.
- **Owner decision: open-source, locally run models** for the LLM, STT and TTS (no hosted vendors for
  now). Hosted vendors stay possible later as extra adapters behind the same ports.
- **Target machine:** Apple Silicon (M3 Pro, 18 GB RAM). Everything (LLM, STT, TTS, plus the app)
  must fit in memory at once. `espeak-ng` and `ffmpeg` are already installed. Ollama is not yet.
- **LLM runtime facts relevant to design** (Ollama):
  - Serves open-weight models locally over HTTP (`/api/chat`). The official `ollama` Python client has
    an async client.
  - Supports native **tool calling** for models trained for it (e.g. Qwen3, Llama 3.1+, gpt-oss),
    and **structured output** by passing a JSON schema as `format`, which constrains decoding.
  - Small open models produce malformed or missing tool calls more often than hosted frontier models.
    Domain validation, tool errors fed back to the model, and per-turn caps absorb this; scenario evals
    measure it.
  - There is no prompt caching across requests in the hosted-API sense. Ollama keeps the model loaded
    (`keep_alive`) and reuses the KV cache for a shared prefix, so keep the system prompt and tool list
    stable and first.
  - Reasoning models (Qwen3) can have thinking switched off per request for lower latency on
    conversational turns.
- **Speech runtime facts:** faster-whisper (CTranslate2) runs Whisper on CPU with int8, returns the
  detected language, and is pip-installable on every platform. Kokoro (82M parameters, ONNX build)
  speaks en / es / pt and more on CPU using `espeak-ng` for phonemes. Model weights download on first
  use (about 0.5 GB for Whisper `small`, about 0.3 GB for Kokoro, about 5 GB for an 8B LLM at Q4).

## Implementation Contract

What must stay true, however the code is shaped:

1. **Code owns the ticket.** The LLM proposes field values; only deterministic domain validators
   accept them into the ticket. Nothing reaches the stored `ticket` without passing validation.
2. **One validated schema.** Required fields: `order_number` (`NG-` + 6 digits after normalisation
   of spoken and loosely formatted input), `category` (enum `shipping_delay`, `damaged_item`,
   `wrong_item`, `return_refund`, `billing`, `account`, `other`), `description` (non-empty, specific,
   stored verbatim from the customer), `urgency` (enum `low`, `medium`, `high`, `critical`). Optional:
   `customer_name`, `contact_email` (valid email format). Enum values stay in English whatever the
   conversation language.
3. **Rejections carry reasons.** Every rejected value produces a machine-readable reason and a short
   human hint that the agent's next reply can use.
4. **Latest valid value wins.** A correction replaces the field; the previous value stays in the field
   history.
5. **Closing rules are enforced in code.** The conversation can be `complete` only when all required
   fields are valid **and** the customer confirmed the read-back. Otherwise it closes as `incomplete`
   (missing fields listed), `abandoned` (customer left), or `failed` (unrecoverable error).
6. **Bounded behaviour.** Caps on re-asks per field, total user turns, and LLM calls within one turn.
   Hitting a cap leads to a graceful close, never a loop or a crash.
7. **The record is always saved.** Saved after every turn (atomic replace) and finalised at close,
   including on Ctrl-C and on vendor failure. A failed summary never stops the record from being saved.
8. **Stored JSON is a contract.** The record carries `schema_version`. Changing field names or meanings
   requires a version bump.
9. **Untrusted input.** Customer text stays in the user role and can never change the system prompt,
   tool definitions or ticket schema. LLM output is treated as untrusted and validated.
10. **Secrets and PII.** Keys come only from env. Raw transcripts, emails and names are not logged
    above debug level.
11. **Channel independence.** The agent and session logic must not know whether input came from a
    keyboard, a microphone or a test script.
12. **Hermetic unit lane.** `make test` never touches the network, a model runtime or model weights.
13. **Runs fully offline once models are pulled.** No customer data leaves the machine; no paid keys.
    Missing runtime or model → a clear startup message saying exactly what to install or pull.

## Implementation Decisions

These follow the recommended options in the decision notes below. If the owner picks differently,
this section changes with them.

### Modules (deep modules first)

| Module | Responsibility | Interface sketch | I/O? |
|---|---|---|---|
| **Ticket domain** | Field specs, normalisers (spoken order numbers, enum synonyms, email), validators, `TicketDraft` (partial) → `Ticket` (valid) | `apply(draft, proposed_values) → (draft', FieldResults)`; `missing(draft)`; `can_submit(draft)` | Pure |
| **Intake state** | Conversation phase (`collecting` → `confirming` → closed), per-field attempt counters, turn count, close reason; renders the per-turn "state brief" for the LLM | Immutable state + transition functions | Pure |
| **Intake agent** | One customer turn: build the prompt, run a bounded LLM tool loop, route tool calls to the domain, return reply + new state + events | `respond(state, utterance) → TurnOutcome` | Uses `ChatModel` port |
| **Agent tools** | Tool schemas the LLM sees and their handlers: `update_ticket` (propose values; returns accepted / rejected with reasons / still missing), `submit_ticket` (only accepted when `can_submit` and the customer confirmed), `end_conversation` (reason: customer left / cannot provide / out of scope) | Schemas + pure handlers | Pure |
| **Prompts** | System prompt, state-brief template, summary prompt; each with a version id | Constants + render functions | Pure |
| **Summariser** | End-of-conversation summary with structured output (`summary`, `key_points`, `customer_goal`, `next_action`); deterministic fallback from the ticket if the LLM call fails | `summarise(record) → Summary` | Uses `ChatModel` |
| **Session runner** | Channel-agnostic loop: greet → receive → agent → send → persist; caps, Ctrl-C, closing, summary, final save | `run(channel) → ConversationRecord` | Orchestrates ports |
| **Channels** | `TextChannel` (stdin/stdout), `VoiceChannel` (audio in → STT, TTS → audio out, prints text alongside), `ScriptedChannel` (list of utterances, for tests and demos) | `receive() → Utterance | EndOfInput`; `send(reply)` | Edge |
| **Ports + adapters** | `ChatModel` (Ollama / Fake scripted), `SpeechToText` (faster-whisper / Fake), `TextToSpeech` (Kokoro / Fake), `AudioIO` (sounddevice / Fake), `ConversationRepository` (JSON files / in-memory), `Clock` + `IdGenerator` (system / fixed) | Protocols | Edge |
| **Settings + composition root** | `Settings` (pydantic-settings, `INTAKE_` prefix); one factory module builds the app for a channel | `build_session(settings, channel_kind)` | Edge |

Extension points reserved for the bonus PRDs (no code in this PRD):
- **RAG (B3):** a `Retriever` port exposed to the agent as a `search_knowledge_base` tool. The tool
  registry must make adding a tool a local change.
- **Sentiment (B1) / language (B2):** a per-turn `TurnSignals` slot on each stored turn and a
  conversation-level rollup field in the record (empty for now). STT language detection already fills
  `language` in voice.
- **Cross-session memory (B4):** `ConversationRepository` gains a lookup by order number / email later;
  the record already stores both fields in normalised form.

### Persisted record (schema v1)

One file per conversation at `data/conversations/<YYYY-MM-DD>/<conversation_id>.json`:

- `schema_version`, `conversation_id`, `channel` (`text` | `voice`), `status` (`in_progress` |
  `complete` | `incomplete` | `abandoned` | `failed`), `started_at`, `ended_at` (UTC ISO-8601),
  `language`
- `ticket` — the validated ticket incl. `ticket_id`, or `null` when not complete
- `draft` — the latest partial values (also for incomplete conversations), `missing_fields`
- `field_events[]` — turn index, field, proposed value, accepted?, reason code
- `turns[]` — index, role, text, timestamp, latency; voice turns add STT confidence / detected language
  / audio duration; reserved `signals` slot
- `summary` — `{summary, key_points[], customer_goal, next_action, generated_by}` or `null` +
  `summary_error`
- `errors[]` — timestamp, stage (`llm` | `stt` | `tts` | `audio` | `storage`), kind, message
- `metadata` — app version, prompt version, model ids per job, STT/TTS vendor + model, caps used

### Conversation flow

1. Greet with what the agent needs; invite the customer to describe the problem.
2. Each turn: the agent receives the utterance plus a system "state brief" (fields valid so far,
   missing ones, last rejections, attempts left). The LLM may call `update_ticket` (any number of
   fields), sees the validation result, then writes the reply.
3. When nothing required is missing → phase `confirming`: read back, ask for yes/correction.
4. Customer confirms → `submit_ticket` → `ticket_id` read back → close `complete`.
5. Customer corrects → back to `collecting` for that field.
6. Caps or `end_conversation` → close `incomplete` / `abandoned` with the reason stated to the customer.
7. On close: summary (with fallback) → final save.

### Error handling matrix

| Failure | Behaviour |
|---|---|
| Ollama not running / model not pulled (startup) | Refuse to start with the exact fix (`ollama serve`, `ollama pull <model>`); never a stack trace |
| LLM timeout / connection error mid-conversation (after one bounded retry) | Reply with a fixed apology + ask to repeat; record error; after N consecutive failures close as `failed` with a goodbye line |
| LLM returns malformed tool-call JSON, an unknown tool, or text-only when a tool was needed | Tool error fed back once; then a fallback reply generated from state |
| LLM returns no usable reply or exceeds the per-turn call cap | Fixed fallback reply asking for the next missing field (generated from state, no LLM) |
| Tool input fails strict schema / domain validation | Returned to the model as a tool error with reasons; never stored |
| STT empty / low-confidence / error | "Sorry, I didn't catch that" (TTS); error recorded; after N failures offer to switch to typing |
| TTS error | Print the reply as text, record error, continue |
| Audio device missing | Exit voice mode with a clear message suggesting `make chat` |
| Storage write error | Log + retry once to a fallback path; never lose the in-memory record before exit |
| Ctrl-C / EOF | Close as `abandoned`, summary attempted with a short timeout, final save |
| Prompt injection in customer text | Treated as ordinary customer text; system rules and schema unchanged; covered by a scenario test |

## Architecture Decision Notes

### ADR-A: Conversation control — code-owned state, LLM-driven dialogue via tool calls
Status: ready
Archive action: create ADR if shipped

Decision:
Code holds the ticket draft, phase and caps. Each turn the LLM sees a state brief and may call tools
(`update_ticket`, `submit_ticket`, `end_conversation`). Code validates each call against the tool
schema and the domain rules and returns the result before the LLM writes its reply.

Context:
The brief grades natural conversation and reliable validated extraction. Voice adds a latency budget
(target p50 under ~3 s per turn). Corrections, multi-field answers and "I don't know" must all work.

Alternatives considered:
- One structured-output call per turn returning `{reply, field_updates}`: fewest calls, but the reply
  is written before validation, so it can confirm a value code then rejects.
- Code-led state machine (code picks the next question; LLM only extracts and phrases): most
  predictable, but rigid; struggles with multi-field answers and off-script questions.
- LangGraph graph with checkpointer: explicit nodes and persistence, but heavy for one loop; see ADR-F.
- Speech-to-speech realtime model: weakest control over extraction and validation.

Consequences:
- Positive: replies are grounded in the validation result; adding RAG is just another tool; flow
  rules (closing, caps) are testable without an LLM.
- Negative: turns that update fields cost two LLM calls (tool call → reply), adding latency.
- Risks: model skips calling the tool and "remembers" a value only in prose → state brief makes
  missing fields explicit every turn; scenario tests assert on the stored ticket, not on reply text.
  Small local models (ADR-B) make this more likely → if scenario evals show unreliable tool calls,
  the agent can switch to a two-step turn (JSON-schema-constrained extraction call, then reply call)
  behind the same `respond` interface without touching the domain.

Confirmation:
Unit tests drive the agent with a scripted Fake model and assert state transitions; no code path
writes ticket fields except the domain `apply`; scenario runs show rejection → re-ask → acceptance.

Missing info:
None (confirmed by owner 2026-12-05).

### ADR-B: LLM — open-weight model served locally by Ollama
Status: ready
Archive action: create ADR if shipped

Decision:
The `ChatModel` port gets an Ollama adapter (official async `ollama` client) using native tool calling,
and JSON-schema `format` for the summary. The model is a setting per job (`INTAKE_LLM_MODEL`,
`INTAKE_SUMMARY_MODEL`). Default for both: **Qwen3 8B** (`qwen3:8b`), with thinking off for
conversation turns. **gpt-oss 20B** (`gpt-oss:20b`) is the quality option if evals show the 8B model
mis-extracting.

Context:
Owner decision: open-source models for now, run locally. The machine has 18 GB of memory shared by
the LLM, Whisper and Kokoro. Voice turns are latency-bound and run up to two LLM calls. The brief
asks for a model chosen "considering the use case", so the rationale is written down.

Alternatives considered:
- Llama 3.1 8B: solid tool calling, weaker Spanish and Portuguese, which matters for B2.
- Mistral Small 24B / Gemma 27B class: better quality, but around 14–17 GB at Q4 leaves no room for
  speech models on 18 GB.
- gpt-oss 20B as the default: strongest tool use in this size class, about 13 GB and slower per turn.
  Kept as the setting-level upgrade.
- llama.cpp server or vLLM directly: more control, more setup for the grader. Ollama is one
  `brew install` plus `ollama pull`.
- Hosted Claude (originally proposed): better extraction, but needs paid keys and sends data off the
  machine. Remains possible later as another adapter behind the same port.

Consequences:
- Positive: free, offline, private (no customer data leaves the machine); grader needs no keys.
- Negative: weaker tool-call reliability than frontier hosted models; first run downloads about 5 GB;
  latency depends on the grader's hardware.
- Risks: malformed or missing tool calls → schema validation + tool errors fed back + caps + fallback
  replies; scenario evals in the integration lane measure the extraction success rate per model.
  The two-step fallback in ADR-A stays available.

Confirmation:
`metadata.models` in every record; integration scenarios pass on the configured model; no hosted-LLM
SDK in `pyproject.toml` unless a later ADR adds one.

Missing info:
None. The model tag is a setting; changing the default needs no new ADR.

### ADR-C: Speech — faster-whisper (STT) + Kokoro (TTS), both local and open-source
Status: ready
Archive action: create ADR if shipped

Decision:
`SpeechToText` adapter on **faster-whisper** (Whisper `small` by default, int8 on CPU, language
detection on). `TextToSpeech` adapter on **Kokoro** (ONNX build, one voice per supported language).
Model sizes and voices are settings.

Context:
Owner decision: open-source speech, run locally. Voice is a core requirement and voice quality carries
the demo. Multi-language (B2) needs STT language detection and TTS voices for es/pt.

Alternatives considered:
- mlx-whisper: fastest on Apple Silicon, but Mac-only. Could be added later as a second STT adapter.
- whisper.cpp: fast, but needs a native build or binary bindings; more setup.
- Piper TTS: very fast and light, with many language voices; sounds more robotic. Fallback if Kokoro
  is too slow on the grader's hardware.
- Coqui XTTS: voice cloning and high quality, but heavy (needs torch) and the licence restricts
  commercial use.
- Hosted ElevenLabs (originally proposed): best voices, but needs a paid key and network access.

Consequences:
- Positive: free, offline, private; language detection and multilingual voices come built in.
- Negative: CPU inference adds latency (rough budget on an M3 Pro: STT about 0.5–1.5 s per utterance,
  TTS about 0.3–1 s per reply); about 0.8 GB of weights to download.
- Risks: order numbers mis-transcribed → domain normaliser + mandatory read-back of critical fields;
  slow hardware → smaller Whisper model setting, Piper fallback adapter.

Confirmation:
Integration tests: STT on a committed fixture clip returns the expected text and language; TTS returns
non-empty audio at the expected sample rate. Turn latency is measured in slice 8 and recorded in
the README.

Missing info:
None. Engines are swappable behind the ports.

### ADR-D: Voice interaction mode — turn-based terminal (push-to-talk)
Status: ready
Archive action: create ADR if shipped

Decision:
Voice runs in the terminal: press Enter to start and stop recording (silence detection optional),
utterance → STT → agent → TTS → playback, with the transcript printed alongside.

Context:
Must fit the 4–6 h core budget and be easy for a grader to run; demo video is a screen recording.

Alternatives considered:
- Small web UI (FastAPI + browser mic): nicer demo, extra surface (frontend, websockets, CORS).
- Realtime streaming with VAD and barge-in (LiveKit Agents / Pipecat): best UX, much more
  infrastructure; better described as a README improvement.

Consequences:
- Positive: smallest surface; same session runner as text.
- Negative: no barge-in; turn latency is the sum of the steps.
- Risks: audio device issues on the grader's machine → text mode always available.

Confirmation:
`make voice` runs a full conversation; channel code contains no agent logic.

Missing info:
None (confirmed by owner 2026-12-05).

### ADR-E: Persistence — one JSON record per conversation, schema v1, saved every turn
Status: ready
Archive action: create ADR if shipped

Decision:
`ConversationRepository` port with a JSON-file adapter writing one record per conversation
(atomic temp-file + rename after every turn) and an in-memory Fake.

Context:
The brief requires JSON. Crash-safety and inspectability matter more than query power at this scale.

Alternatives considered:
- Single JSONL log: easy append, harder to read one conversation.
- SQLite: queryable, but not what the brief asks for; a README improvement.

Consequences:
- Positive: human-readable, diffable samples; trivial to test.
- Negative: no cross-conversation queries (B4 adds a small index later).
- Risks: schema drift → `schema_version` + a schema test that pins the field set.

Confirmation:
Storage verification layer opens the file and checks values; schema test in the unit lane.

Missing info:
None (confirmed by owner 2026-12-05 as the starting point; expected to evolve — e.g. an index or
SQLite for B4, LangGraph if the flow grows — via a superseding ADR).

### ADR-F: No agent framework — plain asyncio + the ChatModel port
Status: ready
Archive action: create ADR if shipped

Decision:
Implement the turn loop directly on the `ChatModel` port (manual tool loop, bounded; the Ollama
adapter uses the plain `ollama` client) instead of LangGraph, LangChain or another framework.

Context:
The loop is small (≤3 model calls per turn, three tools). Graders read the code; fewer layers make
the design visible.

Alternatives considered:
- LangGraph: built-in checkpointing and graph visualisation; adds a dependency and concepts for little
  gain here. Skills exist in the repo if this changes.
- LangChain / LlamaIndex agent wrappers over Ollama: less loop code, but hide the prompt and tool-call
  handling we need to control and test, and add heavy dependencies.

Consequences:
- Positive: full control over caps, errors and state; easy to test with a scripted Fake.
- Negative: we own the loop code.
- Risks: loop grows complex with more tools → keep the tool registry generic.

Confirmation:
No framework dependency in `pyproject.toml`; tool loop covered by unit tests with the Fake model.

Missing info:
None (confirmed by owner 2026-12-05 as the starting point; expected to evolve — e.g. an index or
SQLite for B4, LangGraph if the flow grows — via a superseding ADR).

### ADR-G: Testing strategy — Fakes in the unit lane, real-vendor scenarios in the integration lane
Status: ready
Archive action: no ADR needed (already a rule in AGENTS.md)

Decision:
Every port has a Fake; `make test` is hermetic. Real-vendor contract tests and scripted conversation
scenarios run in `make test-integration`, asserting on the stored record rather than on reply wording.

Context:
Already set by the repo base (AGENTS.md non-negotiables 5 and 8).

Alternatives considered:
- Recorded HTTP cassettes: brittle with streaming/audio; rejected.

Consequences:
- Positive: fast, free CI; real behaviour still checked before a PR.
- Negative: integration lane needs Ollama running and model weights pulled, and is slow on CPU.
- Risks: Fakes drift from reality → adapter contract tests in the integration lane.

Confirmation:
CI runs only the unit lane; PR `Verified:` blocks list integration runs when adapters or prompts change.

Missing info:
None

## Testing Decisions

- Good tests check external behaviour: what ends up in the ticket/record and what the customer is
  told, never private helpers or mock call shapes.
- **Ticket domain:** table-driven tests for normalisers and validators (spoken forms such as
  "n g one two three four five six", "NG 123456", lowercase, wrong length, enum synonyms such as
  "broken" → `damaged_item`, "asap" → `high`/`critical` handling, email formats).
- **Intake state / closing rules:** transitions, caps, `can_submit`, confirm → correct → confirm loop.
- **Agent:** scripted Fake `ChatModel` returning tool calls; assert accepted/rejected fields, tool
  results fed back, per-turn call cap, fallback reply on failure.
- **Session runner:** `ScriptedChannel` + all Fakes + in-memory or tmp-dir repository; assert the
  stored record for happy path, correction, incomplete, abandoned (EOF), vendor failure.
- **Summariser:** structured output parsed; fallback used when the Fake raises.
- **Schema test:** record JSON field set and `schema_version` pinned.
- **Integration lane** (needs Ollama running with the model pulled; skips with a clear reason
  otherwise): Ollama tool-call round-trip; faster-whisper on a committed fixture clip; Kokoro returns
  audio; 6 scripted scenarios against the real local LLM (happy path, multi-field first turn,
  invalid order number then valid, correction after read-back, refuses order number → incomplete,
  prompt injection attempt) asserting on the stored record.
- No prior-art tests yet besides the smoke test; the first slice sets the pattern.
- The implementation must satisfy `.agents/docs/review.md` (the PR review rubric). This is a standing
  acceptance criterion on every task generated from this PRD.

## Task Planning Notes

Suggested slices, in order. Each one ends green on `make check && make test`.

1. **Tracer bullet (text, Fake LLM):** `make chat` runs a conversation that collects just the
   order number through the real session runner, text channel, agent tool loop (scripted Fake model),
   domain validation and JSON repository → one record on disk. Establishes module layout, settings,
   composition root and the Fake pattern.
2. **Full ticket schema + validators:** all fields, normalisers, rejection reasons, field history.
3. **Real LLM adapter + prompts:** Ollama `ChatModel` with tool calling, tool-schema validation,
   startup checks (runtime up, model pulled), error mapping; state brief; first integration test;
   manual conversation run.
4. **Flow rules:** confirmation read-back, corrections, caps, `incomplete` / `abandoned` closes,
   ticket id.
5. **Summary:** summariser with structured output + fallback; stored in the record.
6. **Error-handling hardening:** LLM failure fallbacks, Ctrl-C/EOF, storage failure, injection scenario.
7. **Speech ports + local adapters:** faster-whisper STT and Kokoro TTS with Fakes, a fixture clip and
   integration tests.
8. **Voice channel:** audio I/O, `make voice`, STT failure → retry / switch to typing, TTS failure → text.
9. **Scenario runner + samples:** scripted scenarios in the integration lane; curated records in
   `docs/samples/`.
10. **Evals:** `make eval` harness — extraction precision/recall, conversation success rate, summary
    key-point coverage, STT WER / order-number exact match, per-stage latency; dated reports in
    `docs/evals/`, model comparisons. Evidence for ADR-B/ADR-C.
11. **Regression task:** run every verification layer end to end (unit, conversation, storage, voice).

Standing criteria on every task: proper error handling for the slice (tested failure paths, specific
exceptions, customer-facing fallbacks, `errors[]` records) and a README update (**Progress** row +
**Key design decisions**).

Risky areas: tool-call reliability of the local 8B model (slice 3; measure with scenarios early and
switch to the ADR-A two-step fallback if needed), audio devices (slice 8), latency per voice turn on
CPU/Metal (measure in slice 8, record in the README), memory pressure with LLM + Whisper + Kokoro
loaded together.

Expected verification layers per slice: unit always; conversation from slice 1; storage from slice 1;
voice in slices 7–8; integration whenever an adapter or prompt changes.

All decision notes are ready; slices 1–6 follow ADR-A, B, E, F and slices 7–8 follow ADR-C, D.

## Out of Scope

- Bonus features (sentiment, multi-language, RAG, cross-session memory). Extension points only.
- Real order lookup, CRM or ticketing integration; order numbers are validated by format only.
- Authentication, telephony (SIP/PSTN), web UI (unless ADR-D picks it), deployment infrastructure.
- Human handoff beyond recording `next_action` in the summary.
- README architecture write-up and demo video (their own PRD at the end, fed by `/archive`).

## Further Notes

- Default product framing (Nimbus Gear, the `NG-` order format, the category list) is invented for the
  case and can change before slice 2 at no cost.
- Running cost is zero (local models); the trade is hardware and latency. The README should give the
  measured turn latency and memory footprint, and name hosted LLM/speech adapters as the obvious
  upgrade path behind the existing ports.
- Scalability notes for the README (not built): stateless session workers behind a queue, model
  serving moved from local Ollama to a GPU inference server (vLLM / TGI) or a hosted API, record store
  moved to object storage or a database, per-tenant prompts/config, tracing per turn, streaming
  STT/LLM/TTS for latency.
