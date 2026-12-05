.DEFAULT_GOAL := help
.PHONY: help setup chat voice scenarios eval check format lint typecheck test test-unit test-integration docker-test docker-test-integration next-task run-tasks

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

setup: ## Install deps into .venv (uv)
	uv sync

chat: ## Text conversation in the terminal
	uv run python -m intake_agent

voice: ## Push-to-talk voice conversation (real local models: Ollama, Whisper, Kokoro)
	INTAKE_USE_FAKES=false uv run python -m intake_agent --voice

N ?= 3
CHANNEL ?= both
scenarios: ## Replay the PRD scenarios N times on the real local models, print the table (N=3 CHANNEL=both|text|voice)
	INTAKE_USE_FAKES=false uv run python -m intake_agent.scenarios --runs $(N) --channel $(CHANNEL)

SUITE ?=
MODELS ?=
STT_MODELS ?=
RUNS ?= 1
eval: ## Eval suites on the real local models -> docs/evals/ (SUITE=extraction MODELS="qwen3:8b qwen3:4b" STT_MODELS="small base" RUNS=3)
	INTAKE_USE_FAKES=false uv run python -m intake_agent.evals --runs $(RUNS) $(if $(SUITE),--suite $(SUITE)) $(if $(MODELS),--models $(MODELS)) $(if $(STT_MODELS),--stt-models $(STT_MODELS))

check: ## Green gate: format check + lint + typecheck
	uv run ruff format --check src tests
	uv run ruff check src tests
	uv run ty check src tests

format: ## Auto-format + autofix lint
	uv run ruff format src tests
	uv run ruff check --fix src tests

lint: ## Lint only
	uv run ruff check src tests

typecheck: ## Type-check only
	uv run ty check src tests

test: test-unit ## Default test lane (hermetic unit tests)

test-unit: ## Hermetic tests: Fake adapters, no network, no keys
	uv run pytest tests/unit -q

test-integration: ## Real local models (Ollama LLM, Whisper STT, Kokoro TTS); needs them installed
	uv run pytest tests/integration -q -m integration

docker-test: ## Green gate (check + unit tests) inside a clean container
	docker compose run --rm --build test

docker-test-integration: ## Integration lane in a container; Ollama runs on the host
	docker compose run --rm --build integration

next-task: ## Show the next unblocked task in .tasks/
	@bash .agents/scripts/next-task.sh

run-tasks: ## Run all pending tasks, fresh CLI context each (CLI=claude|codex)
	@bash .agents/scripts/run-tasks.sh
