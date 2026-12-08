# Nimbus Gear support intake

Nimbus Gear is a fictional outdoor shop. Its support agent interviews a customer by text or voice, in English, Spanish or Portuguese, and collects the order number, what went wrong, the problem category and the urgency. Code validates every value, reads the ticket back for confirmation, and stores a JSON record with the transcript, the ticket and a summary with key points. Along the way the agent answers shop-policy questions from a knowledge base, recognises a returning customer, and offers a person when the customer is frustrated.

**[Watch the demos](https://nimbus-intake-demo.vercel.app/demo/) (no password) · [Try the live app](https://nimbus-intake-demo.vercel.app) (password: ask the owner) · [Acceptance results](docs/acceptance/README.md) · [Sample ticket](docs/samples/complete_all_fields.json)**

## Demos

| What | Where |
| --- | --- |
| Demo videos | [Demo gallery](https://nimbus-intake-demo.vercel.app/demo/): a [captioned voice conversation](public/demo/nimbus-demo.mp4) on the local stack and a [browser walkthrough](public/demo/web-walkthrough.mp4), with the [stored records](public/demo/records/) of each conversation |
| Live app | [nimbus-intake-demo.vercel.app](https://nimbus-intake-demo.vercel.app): chat or push-to-talk in the browser, on hosted open models (Groq). Password protected because every visitor spends the free model quota |
| Every requirement, run end to end | [Acceptance results](docs/acceptance/README.md): all 17 cases pass locally and 5 of 5 on the live app, each with its transcript, checks and stored record ([how it works](#acceptance-run)) |
| Stored records | [Sample records](docs/samples/README.md): complete, corrected, incomplete, spoken, and a prompt-injection attempt |
| Evaluation reports | [Evaluation notes](docs/evaluation-notes.md): measured results per change, held-out test sets, the [requirements coverage](docs/evaluation-notes.md#requirements-coverage) table |

Try it with "My order is NG-482913. The zipper on my sleeping bag broke on the first night." Then give an urgency in your own words ("I need it before my trip on Saturday"), ask how refunds work, correct a detail at the read-back, or say you want to talk to a person.

## Requirements and where they are met

| Brief | How | Shown in |
| --- | --- | --- |
| Natural conversation, one question at a time | The model leads the dialogue with the ticket state in its prompt; several fields in one message, out of order, small talk and questions are handled | `en_all_fields_at_once`, `en_one_field_at_a_time`, `en_off_topic_and_small_talk` |
| Collect order number, category, description, urgency | Required fields in the ticket domain; code decides when the ticket is complete and asks for what is missing | every complete case |
| Extract and validate into a structured format | The model proposes values only through strict tool calls; Python normalises and validates each one and returns a reason when it refuses | `en_invalid_order_number` (`12345` refused, reason recorded) |
| Handle errors and invalid input | Reasons the agent can say back, re-ask caps, retries and a fallback model, guards on model replies, a silent recording, prompt injection | `en_invalid_order_number`, `voice_silence`, `en_prompt_injection` |
| Maintain context | The whole conversation and a ticket-state brief each turn; corrections overwrite earlier values and are read back again | `en_correction_after_read_back` |
| Store conversations and data as JSON | One record per conversation: transcript with timestamps, ticket, every field event, status, errors, models used | each case's `.json` |
| Data validation | The ticket is built only from a validated draft; an unfinished conversation is stored with its missing fields | `en_customer_leaves_early` |
| Summary with key points | A schema-constrained summary call (summary, key points, customer goal, next action), with a deterministic fallback | every record |
| Python, error handling, LLM and speech of choice | Python 3.12, typed, 2,200+ tests. Chat: Qwen3 8B on Ollama locally, Qwen 3.8 27B on Groq for the web. Speech: faster-whisper and Kokoro locally; Groq Whisper and the browser's voice on the web | `voice_en_spoken_turns`, `voice_es_spoken_turns` |
| Bonus: knowledge base (RAG) | 15 shop articles, BM25 search as a tool, answers cite the article | `en_knowledge_question`, `es_knowledge_question` |
| Bonus: frustration | Phrase detection plus a model tool; code offers human review and records the request | `en_asks_for_a_person` |
| Bonus: multi-turn memory | Memory across conversations, keyed by an HMAC of the order number or email; a returning customer's same issue is linked to the earlier ticket | `memory_same_issue`, `memory_new_issue` |
| Bonus: multiple languages | English, Spanish and Portuguese, decided per turn; every line code writes exists in all three | `es_own_words_urgency`, `pt_full_conversation` |

The case names are rows in the [acceptance results](docs/acceptance/README.md). The [requirements coverage](docs/evaluation-notes.md#requirements-coverage) table maps each requirement to code and to measured evidence.

## Run locally

Install [uv](https://docs.astral.sh/uv/), then open the web app with its offline test model:

```bash
git clone https://github.com/Zanuro/support-intake-agent.git
cd support-intake-agent
uv sync
make web            # http://localhost:8000, offline Fakes, no model needed
```

For real conversations, install and start [Ollama](https://ollama.com):

```bash
ollama pull qwen3:8b
INTAKE_USE_FAKES=false make chat                       # text, in the terminal
make setup && make voice                               # voice: push-to-talk (Apple Silicon); HANDS_FREE=1 to just talk
INTAKE_USE_FAKES=false INTAKE_MEMORY=files INTAKE_SESSION_SECRET=$(openssl rand -hex 32) make web
```

The last line serves the web page on the local model, remembers returning customers in `data/memory/`, and transcribes the page's microphone with the local Whisper (after `make setup`; the first spoken turn loads the model). Records are written to `data/conversations/<date>/`. The [setup and hosting guide](docs/running.md) covers configuration, the hosted models, deployment and voice controls.

## Architecture overview

The model talks; code decides. The model proposes ticket values only through tool calls. The ticket domain, plain deterministic Python, validates them, tracks what is missing, owns the read-back and the confirmation, and closes the conversation. Every outside service (chat model, speech, audio, storage, memory, knowledge base) sits behind a port with an offline Fake, so every conversation runs in tests without a model.

```mermaid
flowchart LR
    customer(["Customer"]) <--> channels["Channels<br/>terminal text · terminal voice<br/>web page (FastAPI)"]
    channels <--> session["Session runner<br/>one turn at a time<br/>saves the record every turn"]
    session <--> agent["Intake agent<br/>bounded tool loop<br/>reply checks"]
    agent <--> domain["Ticket domain<br/>normalise · validate<br/>phase · caps · read-back"]
    agent --> llm["ChatModel<br/>Ollama · Groq"]
    agent --> kb["Knowledge base<br/>BM25 over 15 articles"]
    session --> memory["Customer memory<br/>files · Postgres"]
    session --> store["Records<br/>JSON files · browser download<br/>Neon event archive"]
    session --> summary["Summariser"]
    channels --> speech["Speech<br/>Whisper · Kokoro<br/>Groq Whisper · browser voice"]
```

Each customer turn runs in three stages ([details](docs/architecture.md#3a-how-a-turn-flows-task-067)):

```mermaid
flowchart TD
    said(["Customer message"]) --> code{"Can code answer<br/>without the model?"}
    code -- "a request for a person, a goodbye,<br/>a plain yes to the read-back" --> fixed["Code's own line<br/>(review, close, submit)"]
    code -- "anything else" --> model["Model turn: at most 3 calls<br/>tool calls validated by the domain<br/>reply checks, each at most once"]
    model --> backstops["Code's backstops<br/>a stated value saved · a clear yes submits"]
    backstops --> reply["Reply: read-back, recall line,<br/>offer of a person, or the model's words"]
```

The web app is the same session runner behind a FastAPI API on Vercel. Between requests the conversation travels in an HMAC-signed token, so the server keeps no session state. [Architecture](docs/architecture.md) has the component, sequence and lifecycle diagrams and the scaling path.

## Key design decisions

- **Validation in code, not in the prompt.** Order numbers, categories and urgencies are normalised and checked by Python; a refused value comes back to the model with a reason it can say to the customer. A value must be grounded in what the customer said, so the model can't invent one.
- **Code owns the read-back and the submit.** Code reads the ticket back in fixed words and only a clear yes to that read-back submits it; the model can't claim a ticket is submitted.
- **Code answers what it can decide alone.** Goodbyes, a plain yes to the read-back and requests for a person never reach the model, and code reads the answer to "same issue or new?" itself.
- **A bounded, checked model turn.** At most three model calls per turn. A reply that is cut off, gives a number for the wrong case, skips a needed tool call, leaves an own-words urgency unsaved or is in the wrong language goes back to the model once.
- **Open-weight models, local first.** Qwen3 8B on Ollama runs the whole agent offline, with tool calling; the web uses an OpenAI-compatible endpoint (Groq) with a fallback model when rate limited. Speech is local (faster-whisper, Kokoro) or hosted (Groq Whisper) behind the same ports.
- **Ports and Fakes everywhere.** 2,200+ hermetic tests run every flow without a model or network; separate lanes run the real local models, Postgres and the live site.
- **Measured, not assumed.** Model-affecting changes were compared on the local model against held-out conversations written by someone else; the numbers are in [Evaluation notes](docs/evaluation-notes.md).
- **Privacy by default.** Raw identifiers never reach logs; memory keys are HMACs; the live archive keeps structured events without free text for 90 days; the page password lives only in Vercel.

The full list with the reasoning and the alternatives considered is in [Design notes](docs/design-notes.md), and the [ADRs](docs/adr/) record the main decisions.

## Testing and evaluation

```bash
make check && make test        # format, lint, types; 2,200+ hermetic tests
make docker-test               # the same gate in a clean container
make test-integration          # the real local models (Ollama, Whisper, Kokoro)
make eval                      # evaluation suites on the local models -> docs/evals/
make acceptance                # every requirement through the web API -> docs/acceptance/
```

### Acceptance run

`make acceptance` drives the web API the page uses, with a scripted customer per case: typed turns, spoken turns (macOS `say`, encoded like the browser's recordings and sent to the server's Whisper), or a silent clip. Checks run on each stored record and the results page lists every transcript. Point it at the live app with `URL=https://nimbus-intake-demo.vercel.app PASSWORD_FILE=<file> CASES=live PAUSE=60`. The latest results are in [docs/acceptance](docs/acceptance/README.md).

## Known limitations

These are measured weaknesses of the current release.

- **Free hosted quota.** The live app runs on Groq's free tier, which limits tokens per minute. Several quick conversations in a row hit the limit; the app then answers with the fallback model, retries, or asks the customer to wait a minute. A paid tier or a second provider removes this.
- **Policy search across languages.** Search matches words and the articles are English with translated tags. On 52 independently written questions the right article comes first for 15 of 26 in Spanish and 15 of 26 in Portuguese. The customer's own words are searched as well as the model's rewording (TASK-064), so a misleading rewording no longer hides the right article.
- **Urgency in the customer's own words** ("I need it before my trip on Saturday") is read by the model and confirmed at the read-back. On 25 independently written conversations it was saved correctly in 20 (17 before TASK-063, 6 before TASK-056).
- **Frustration that never names a person.** The offer of human review caught 45 of 75 independently written requests and complaints, with 3 unwanted offers out of 75.
- **Spoken details.** Voice struggles with email addresses said naturally, Whisper sometimes drops a digit of an order number, and spelled ticket IDs use English letter names in Spanish and Portuguese. Hands-free mode was tested on synthetic audio and with headphones, not in a noisy room.
- **One run per case.** Most results come from one run per case on the local model; small differences between runs are within the model's variation.
- The deterministic summary check misses paraphrases (one correct summary scored 46 of 47 expected facts for this reason).

## Potential improvements

In priority order; [Remaining improvements](docs/evaluation-notes.md#remaining-improvements) has the detail behind each.

1. **Multilingual retrieval.** Hybrid or embedding search across languages, measured on questions written independently of the articles.
2. **Hosted capacity.** A paid tier or a second provider for the live app, then re-measure the hosted model without throttling.
3. **Repeat the evaluations** with at least three runs per case, and run `make acceptance` in CI against a preview deployment.
4. **Spoken input.** Email recognition and spelling, localised letter names, fewer dropped digits, a neural voice detector and end-to-end latency measured in the browser.
5. **Frustration detection.** A small classifier trained on independently written complaints, to catch frustration that never asks for a person.
6. **Answer checking.** Check that each policy answer ties every fact to the right condition in the cited article.
7. **Operations.** Per-stage traces and alerts, a web view for the human-review queue (today a command-line tool), and, only if traffic needs them, external record storage, dedicated speech workers and a phone channel.

## Before handing over

- The repository is private until the owner makes it public; until then reviewers need access or an archive.
- The live app's password is set in the Vercel project only. The Turnstile bot check and Sentry reporting are built but off until their keys are added (see the [hosting guide](docs/running.md)).

## Repository map

| Path | What |
| --- | --- |
| `src/intake_agent/domain/` | Ticket fields, validation, intake state machine, languages, memory keys |
| `src/intake_agent/agent/` | The intake agent's tool loop, tools, prompts, reply checks, fixed lines, summariser |
| `src/intake_agent/session.py` | The session runner: one turn at a time, records, memory, closing |
| `src/intake_agent/web/` | FastAPI app, signed session tokens, rate limits, Vercel composition |
| `src/intake_agent/{llm,speech,audio,storage,memory,knowledge}/` | Ports, real adapters and Fakes |
| `knowledge_base/` | The 15 shop articles |
| `tests/` | Unit (hermetic), integration (local models), Postgres and live lanes |
| `scripts/acceptance.py` | The acceptance run |
| `docs/` | Architecture, design notes, evaluation notes, ADRs, samples, acceptance results |

Implementation history, task by task, is in [Development history](docs/development-history.md).
