# Nimbus Gear support intake

Nimbus Gear is a fictional outdoor shop. Its support agent interviews customers in English, Spanish, or Portuguese, reads their ticket back for confirmation, and produces a downloadable JSON record with the transcript, validated fields, and a support summary. The live demo archives structured turn events in Neon for 90 days. The archive excludes free text and contact details.

**[Try the live app](https://nimbus-intake-demo.vercel.app) (password protected, ask the owner) · [Watch the demos](https://nimbus-intake-demo.vercel.app/demo/) (no password) · [Open a sample ticket](docs/samples/complete_all_fields.json)**

## Try a conversation

Start with “My order is NG-482913. The zipper on my sleeping bag broke on the first night.” Give an urgency, ask how refunds work, or correct a detail during the read-back. The agent can cite shop policies during intake and link a returning customer’s report to an earlier ticket. Ask for a human to enter the demo’s private review queue. Try “Why do I have to repeat myself?” to hear the offer. You can decline and continue your ticket. Continue an unfinished case by identifying the same issue, or choose **Resume from JSON** to restore all fields from your downloaded record.

The [demo gallery](https://nimbus-intake-demo.vercel.app/demo/) includes a [captioned local voice recording](public/demo/nimbus-demo.mp4) and a [browser walkthrough](public/demo/web-walkthrough.mp4). You can inspect the [records from the voice demo](public/demo/records/) alongside the video.

## Run locally

Install [uv](https://docs.astral.sh/uv/), then run these commands to open the web app with its offline test model.

```bash
git clone https://github.com/Zanuro/support-intake-agent.git
cd support-intake-agent
uv sync
make web
```

Open [localhost:8000](http://localhost:8000). For a real conversation in the terminal, install and start [Ollama](https://ollama.com), then run:

```bash
ollama pull qwen3:8b
INTAKE_USE_FAKES=false make chat
```

To use the web page with the same local model, give it a session secret, and memory to remember returning customers:

```bash
INTAKE_USE_FAKES=false INTAKE_MEMORY=files INTAKE_SESSION_SECRET=$(openssl rand -hex 32) make web
```

The page's microphone works locally too: after `make setup`, the local Whisper that `make voice` uses transcribes the browser's recordings. The first spoken turn loads the model, which takes a few seconds.

For voice on an Apple Silicon Mac, run `make setup` then `make voice` for push-to-talk or `make voice HANDS_FREE=1` for hands-free. With headphones, add `INTAKE_VOICE_HEADSET=true` to interrupt by speaking. Speech weights download on first use. Local conversation records are written to `data/conversations/<date>/`. The [setup and hosting guide](docs/running.md) covers configuration, hosted models, and voice controls.

## How it works

The model proposes ticket fields. Python validates them, controls the read-back and confirmation, and writes the record. The local stack uses Ollama for chat, Whisper for recognition, and Kokoro for speech. The web app uses FastAPI and can run against a hosted model.

Run `make check && make test` for the offline checks, or `make eval` with the local models installed to reproduce the evaluation suites.

- [Architecture and design decisions](docs/design-notes.md) · [Component diagrams](docs/architecture.md)
- [Local and hosted evaluation results](docs/evals/2026-12-07-repeat/README.md) · [Remaining improvements](docs/evaluation-notes.md#remaining-improvements)
- [Case requirements](docs/SCOPE.md) · [Implementation history](docs/development-history.md) · [Recording the demos](docs/recording-demos.md)

## What’s still missing

The core requirements and all four bonus features (frustration handling with human review, Spanish and Portuguese, policy answers, and memory across sessions) are built. The [requirements coverage](docs/evaluation-notes.md#requirements-coverage) maps each one to code and evidence. What follows is left to do.

**Needs the owner.** Three items are waiting on decisions or accounts.

- The repository is private, so reviewers need to be added as collaborators or sent an archive.
- The Cloudflare Turnstile bot check and Sentry error reporting are built but off, since the live demo has no Turnstile keys and no `SENTRY_DSN`. The [hosting guide](docs/running.md) lists the setup steps.
- There is no phone channel. Customers can use the terminal (text or voice) or the web page.

**Known limitations.** These are measured weaknesses in the current release.

- Policy search still misses many short Spanish and Portuguese questions, because it matches words and the articles are English with translated tags. On 52 independently written questions, the right article comes first for 15 of 26 in Spanish and 15 of 26 in Portuguese (TASK-058, up from 8 and 14). On the original benchmark it stays at 51 of 59. Since TASK-064 the customer's own words are searched too, so a misleading rewording by the model no longer hides the right article.
- Most results come from one run per case on the local Qwen3 8B model. Hosted-model quality was measured while the free Groq tier was throttling requests, so it understates the hosted model.
- Voice still struggles with email addresses said naturally, and the browser does not spell an email when it reads the ticket back. Spelled ticket IDs use English letter names in Spanish and Portuguese. Whisper sometimes drops a digit of an order number, so the customer has to repeat it.
- Hands-free mode and interrupting by voice were tested on synthetic audio and with headphones, not on a physical microphone in a noisy room. The voice detector is energy-based, so background speech can keep a turn open.
- An urgency in the customer's own words ("I need it before my trip on Saturday") is read by the model and confirmed at the read-back. On 25 independently written conversations it was saved correctly in 20, against 17 on the same day before TASK-063 and 6 before TASK-056. When the model saves no level for such an answer, code now asks it once more.
- The offer of human review still misses about 4 in 10 requests or complaints about the chat that a person would catch. On 75 messages written independently of the test scripts, it caught 45 of 75 with 3 unwanted offers out of 75 (TASK-054), up from 9 of 75 with phrase matching alone. Most misses are frustration with the chat that never names a person.
- In a live test on 2026-12-08, the hosted fallback model (`openai/gpt-oss-20b`, used while the main model is rate-limited) returned two replies cut off mid-word ("¿En qué puedo ayud"). Such a reply is now asked for again and never shown (TASK-053), but why the model stopped early is not confirmed.
- The deterministic summary check misses paraphrases. One correct summary scored 46 of 47 expected facts for this reason.

**Potential improvements, in priority order.**

1. Make policy search work across languages, with hybrid or multilingual retrieval, and measure it on questions written independently of the knowledge base.
2. Repeat the evaluations with at least three runs per case, and measure the hosted model with enough provider capacity to finish without throttling.
3. Improve spoken input: email recognition, email spelling in the browser, localized letter names, and fewer dropped digits.
4. Test voice in real conditions: a physical microphone in a noisy room, a neural voice detector, and end-to-end browser voice latency.
5. Measure the human-review offer on independently written complaints and routine corrections.
6. Check that each policy answer ties a fact to the right condition in the cited article.
7. Operations: per-stage traces, alerts when the service degrades, and one database connection per request. External record storage, dedicated speech workers and a phone adapter only if real traffic needs them.

[Remaining improvements](docs/evaluation-notes.md#remaining-improvements) has the detail behind each item.
