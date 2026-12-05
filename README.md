# support-intake-agent

Conversational agent for a fictional business that interviews a customer by voice or text,
extracts a validated support ticket, and stores the conversation + ticket + summary as JSON.

> **Status: repo base only.** Scope, agent workflow and tooling are in place; no feature code yet.
> Work starts from `/write-a-prd` → `/prd-to-tasks` → `/next-task`. See [docs/SCOPE.md](docs/SCOPE.md).

## Setup

```bash
uv sync               # Python 3.12 + deps into .venv
cp .env.example .env  # INTAKE_USE_FAKES=false switches to the real local models
make check            # format + lint + typecheck
make test             # hermetic unit tests
make docker-test      # same gate inside a clean container (Docker)
```

Real conversations use local open-source models only, so no API keys are needed
(lands with PRD 001):

```bash
brew install ollama && ollama serve   # LLM runtime (separate terminal)
ollama pull qwen3:8b                  # ~5 GB, default conversation + summary model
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

## System architecture overview

_Proposed in [docs/architecture.md](docs/architecture.md) (diagrams) by
[PRD 001](.prds/001-intake-agent-foundation.md); final once its decisions are confirmed._

## Key design decisions

_Recorded as ADRs in [docs/adr/](docs/adr/) as they are made._

## Potential improvements

_To be written at the end._

## Demo

_Video URL goes here._
