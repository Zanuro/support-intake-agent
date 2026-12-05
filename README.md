# support-intake-agent

Conversational agent for a fictional business that interviews a customer by voice or text,
extracts a validated support ticket, and stores the conversation + ticket + summary as JSON.

> **Status: building PRD 001** (text + voice core). See **Progress** below, the brief in
> [docs/assignment/](docs/assignment/README.md) and the scope in [docs/SCOPE.md](docs/SCOPE.md).

## Setup

```bash
uv sync               # Python 3.12 + deps into .venv
cp .env.example .env  # INTAKE_USE_FAKES=false switches to the real local models
make check            # format + lint + typecheck
make test             # hermetic unit tests
make docker-test      # same gate inside a clean container (Docker)
```

Real conversations use local open-source models only, so no API keys are needed:

```bash
brew install ollama && ollama serve   # LLM runtime (separate terminal)
ollama pull qwen3:8b                  # ~5 GB, default conversation + summary model
INTAKE_USE_FAKES=false make chat      # text chat with the local model (first turn loads it, ~8 s)
make test-integration                 # real-model tests; skip with a reason if Ollama is down
brew install espeak-ng                # phonemes for Kokoro TTS
# faster-whisper and Kokoro weights download on first voice run (~0.8 GB)
```

## Working in this repo (agentic workflow)

| Step | Command / skill |
|---|---|
| Plan a feature | `/write-a-prd` → `.prds/<name>.md` |
| Slice it | `/prd-to-tasks` → `.tasks/TASK-XXX-*.md` |
| Build one slice | `/next-task` (TDD red → green → refactor, then `make check && make test`) |
| Build all slices | `make run-tasks` (fresh CLI context per task) |
| Open / ship a PR | `/create-draft-pr`, `/ship-pr`, `/local-claude-review` |
| Close the PRD | `/archive` (folds knowledge into `docs/`, cleans `.prds/` + `.tasks/`) |

Rules for agents and humans: [AGENTS.md](AGENTS.md) (`CLAUDE.md` is a symlink to it).

## Progress

Updated by every task (`.tasks/`, [PRD 001](.prds/001-intake-agent-foundation.md)).

| Task | What works after it | Try it | Status |
|---|---|---|---|
| 001 Tracer bullet (text) | Text chat collects the order number through the real session runner, bounded tool loop (offline Fake model) and domain validation. An invalid value (`NG-12`) is re-asked with the format hint, `ng 123 456` is accepted as `NG-123456`. A schema-v1 JSON record is saved atomically after every turn; EOF / Ctrl-C close it as `abandoned`. For now the conversation closes `complete` as soon as the order number is valid (read-back and confirmation arrive in 004) | `make chat`, or `printf 'NG-12\nng 123456\n' \| make chat`, then open `data/conversations/<date>/<id>.json` | done |
| 002 Full ticket schema | All ticket fields: `order_number`, `description` (kept in the customer's words, vague text like "help" re-asked), `category` and `urgency` (fixed English enums; everyday words such as "arrived broken" → `damaged_item`, "asap" → `high`, plus a few es/pt words), optional `customer_name` / `contact_email`. Spoken or loose order numbers ("n g one two three four five six", "NG 123-456") become `NG-123456`; wrong digit count, unknown enum values, bad emails and over-long values are rejected with a reason code and a hint. One `update_ticket` call can set several fields; every proposal lands in `field_events`, and `draft` + `missing_fields` are stored. The conversation now closes `complete` only when all four required fields are valid (read-back still arrives in 004); the offline Fake asks for one missing field at a time | `printf 'NG-12\nn g one two three four five six\nhelp\nThe tent pole snapped on first use\narrived broken\nasap\n' \| make chat`, then open the JSON (`field_events`, `draft`, `missing_fields`) | done |
| 003 Local LLM (Ollama) | `INTAKE_USE_FAKES=false` talks to a local `qwen3:8b` through Ollama with native tool calling (thinking off). The model sees the conversation history plus a per-turn `<ticket_state>` brief (accepted values, missing fields, latest rejections with hints, attempts left, next step), so it no longer asks for something already given. Startup checks Ollama and the model: if Ollama isn't running or the model isn't pulled, the app exits with code 2 and the exact command (`ollama serve` / `ollama pull qwen3:8b`), no stack trace. A model failure mid-conversation (timeout, connection lost, model gone, unreadable answer) gives the customer a short apology, lands in `errors[]` (stage `llm`, kind `timeout` / `unavailable` / `model_not_found` / `bad_response`) and the conversation goes on. Broken tool-call JSON, unknown tools and invalid arguments go back to the model as tool errors and are never stored; a reply that repeats the internal brief is replaced. `metadata` records `prompt_version` `intake-v3` and `models.chat` = the real model tag. Measured on 12 scripted runs: 0 malformed calls, 88% of value-bearing turns saved on the first call, 100% after one nudge, p50 turn latency 3.4 s (warm model) | `ollama serve` + `ollama pull qwen3:8b`, then `INTAKE_USE_FAKES=false make chat`, or `printf 'My order is NG-12345\nSorry, it is NG-123457\nThe boots I got are size 44 but I ordered 42\nMedium\n' \| INTAKE_USE_FAKES=false make chat`; `make test-integration` for the real round-trip | done |
| 004 Conversation rules | | | todo |
| 005 Summary | | | todo |
| 006 Failure handling | | | todo |
| 007 Speech adapters | | | todo |
| 008 Voice channel | | | todo |
| 009 Scenarios + samples | | | todo |
| 010 Evals | | | todo |
| 011 Regression check | | | todo |

## System architecture overview

Diagrams and component description: [docs/architecture.md](docs/architecture.md). In short: a
channel-agnostic session runner drives an intake agent; the LLM proposes ticket values only through
tool calls; deterministic domain code validates them and decides when the conversation ends; every
turn is saved to a JSON record; all models (LLM, STT, TTS) run locally behind ports with Fakes.

## Key design decisions

Each task adds or refines entries here. Full rationale: PRD 001 § Architecture Decision Notes (turned
into ADRs in [docs/adr/](docs/adr/) when the PRD ships).

| # | Decision | Why |
|---|---|---|
| A | Code owns the ticket; the LLM changes it only via validated tool calls | Replies always match what was accepted; closing rules testable without a model |
| B | Local open-weight LLM via Ollama (`qwen3:8b` default, `gpt-oss:20b` option) | Free, offline, private; fits 18 GB alongside speech models; good es/pt for multi-language |
| C | faster-whisper (STT) + Kokoro (TTS), local | Open-source, multilingual, language detection built in, no keys |
| D | Turn-based terminal voice (push-to-talk) | Smallest surface; same session code as text; easy for a grader to run |
| E | One JSON record per conversation, saved atomically every turn, `schema_version` | Brief asks for JSON; crash-safe; human-readable samples |
| F | No agent framework — small bounded tool loop | Full control of caps/fallbacks with a small model; whole design visible in one file |
| G | Fakes for every port in unit tests; real models only in the integration lane; same gate in Docker | Fast, free, deterministic CI; real behaviour still checked |
| H | Package layout: `domain/` (ticket rules + record schema, pure) · `agent/` (tool loop, tools, prompts) · `llm/`, `storage/`, `channels/` (port + adapters + Fake each) · `session.py` (runner) · `clock.py` · `config.py` · `factory.py` (only composition root) · `__main__.py` (edge) | Pure core vs I/O edge is visible from the tree; adding a vendor is a new adapter file next to its port |
| I | Unscripted Fake `ChatModel` plays a simple assistant (proposes the customer text as the field it last asked for via `update_ticket`, then re-asks with the hint or asks for the next missing field); scripted Fake calls can carry several fields | `make chat` and end-to-end tests run offline through the same tool loop the real model will use |
| J | Failures never stop the conversation: bad tool calls go back to the model as tool errors and to `errors[]`; empty replies or the per-turn call cap (3) give a reply built from state; a storage failure goes to `errors[]` and the customer is told if the final save fails | Matches PRD error matrix; the customer never sees a stack trace |
| K | Ctrl-C = asyncio cancellation: the runner closes the record as `abandoned`, saves it, then re-raises; stdin is read on a daemon thread so the prompt never blocks exit | One code path for Ctrl-C at the prompt and mid-turn; no hung process |
| L | Every ticket field is defined once in `domain/fields.py`: a `FieldSpec` (required?, max length, question, hint, normaliser) in asking order; `apply`, `missing`, the fallback question and the prompt's field list are all driven by it | Adding a field is a local change (user story 37); prompt and validators can't drift apart |
| M | Validation in code: deterministic normalisers (spoken digits, synonym tables) and machine reason codes (`empty`, `bad_format`, `wrong_length`, `unknown_value`, `not_specific`, `too_long`) with a short customer-facing hint | Same input → same ticket, testable without a model; the model's next reply is grounded in a concrete reason; the support team can filter `field_events` by reason |
| N | Two levels of refusal: a malformed `update_ticket` call (unknown field, non-string value, no fields) is refused as a whole with a tool error listing the allowed fields and goes to `errors[]`; a well-formed call is judged per field, so one bad value never blocks the others | A schema violation means the model misunderstood the tool and must retry; a bad value is ordinary customer input that is re-asked |
| O | The real LLM is an Ollama adapter behind the unchanged `ChatModel` port; pure mapping functions translate port messages/tools to Ollama's request and the reply back; it is unit-tested with a real `ollama.AsyncClient` over an in-process `httpx.MockTransport` (no network), and the factory alone picks Fake vs Ollama and runs the startup check | Vendor stays swappable; the tests exercise the vendor client's real parsing and exceptions without a running server |
| P | Each turn the model gets: system prompt (stable) → conversation history → `<ticket_state>` brief → customer message; the brief is built from the draft and stored `field_events` only (rebuildable from a saved record) and ends with a concrete next step. The adapter sends any non-leading system message as user text, because Ollama hoists every system message into the first system block | Stable prefix first lets Ollama reuse its KV cache across turns; the volatile state sits late, where a small model pays most attention; without the brief the model forgets what was accepted |
| Q | Typed `ChatModelError` hierarchy in the port (`ChatModelUnavailableError`, `ChatModelTimeoutError`, `ModelNotFoundError`, `BadModelResponseError`, each with a `kind`); the adapter maps `ollama`/`httpx` exceptions to it, the agent turns it into an apology (or a state-based follow-up if values were already accepted this turn) plus an `errors[]` entry, the factory into a startup message with the fix command | Vendor exception types never leak past the adapter; failures are classified in the record (PRD user story 39); the customer never sees a stack trace |
| R | Thinking off (`think=False`) for conversation turns; tool schema written as plain `type` + `description` per field, generated from `FIELD_SPECS` | Latency (turns must stay voice-friendly); Ollama's tool model silently drops richer JSON-schema keywords such as the `anyOf` pydantic emits for optional fields, which left the model with untyped fields |
| S | Guard rails for a small model, all in code: a first prose-only answer while required fields are missing gets one nudge to call `update_ticket` (within the 3-call cap; recorded as `missing_tool_call`), a reply that repeats the brief is replaced by a state-based reply (`leaked_state_brief`), tool-call markup left in the text is treated as a malformed call, and a description that only restates an order number is `not_specific` | Measured failure modes of `qwen3:8b`: prose "the urgency is set to medium" without a call, copying the order-number sentence into `description`, echoing the brief; each is caught deterministically instead of trusted to the prompt |

## Potential improvements

_To be written at the end._

## Demo

_Video URL goes here._
