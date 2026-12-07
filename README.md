# Nimbus Gear support intake

Nimbus Gear is a fictional outdoor shop. Its support agent interviews customers in English, Spanish, or Portuguese, reads their ticket back for confirmation, and produces a downloadable JSON record with the transcript, validated fields, and a support summary. The live demo archives structured turn events in Neon for 90 days. The archive excludes free text and contact details.

**[Try the live app](https://nimbus-intake-demo.vercel.app) · [Watch the demos](https://nimbus-intake-demo.vercel.app/demo/) · [Open a sample ticket](docs/samples/complete_all_fields.json)**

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

For voice on an Apple Silicon Mac, run `make setup` then `make voice` for push-to-talk or `make voice HANDS_FREE=1` for hands-free. With headphones, add `INTAKE_VOICE_HEADSET=true` to interrupt by speaking. Speech weights download on first use. Local conversation records are written to `data/conversations/<date>/`. The [setup and hosting guide](docs/running.md) covers configuration, hosted models, and voice controls.

## How it works

The model proposes ticket fields. Python validates them, controls the read-back and confirmation, and writes the record. The local stack uses Ollama for chat, Whisper for recognition, and Kokoro for speech. The web app uses FastAPI and can run against a hosted model.

Run `make check && make test` for the offline checks, or `make eval` with the local models installed to reproduce the evaluation suites.

- [Architecture and design decisions](docs/design-notes.md) · [Component diagrams](docs/architecture.md)
- [Local and hosted evaluation results](docs/evals/2026-12-07-repeat/README.md) · [Remaining improvements](docs/evaluation-notes.md#remaining-improvements)
- [Case requirements](docs/SCOPE.md) · [Implementation history](docs/development-history.md) · [Recording the demos](docs/recording-demos.md)
