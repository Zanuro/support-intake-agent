.DEFAULT_GOAL := help
.PHONY: help setup chat voice web deploy demo scenarios eval acceptance check format lint typecheck test test-unit test-integration test-postgres test-e2e test-live docker-test docker-test-integration next-task run-tasks

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

setup: ## Install deps into .venv (uv), local speech stack included (`local` extra)
	uv sync --extra local

MEMORY ?= files
chat: ## Text conversation in the terminal (remembers returning customers in data/memory; MEMORY=off to forget)
	INTAKE_MEMORY=$(MEMORY) uv run python -m intake_agent

HANDS_FREE ?=
voice: ## Voice conversation (real local models: Ollama, Whisper, Kokoro); push-to-talk, HANDS_FREE=1 to just talk; MEMORY=off to forget
	INTAKE_USE_FAKES=false INTAKE_MEMORY=$(MEMORY) $(if $(HANDS_FREE),INTAKE_VOICE_MODE=hands_free) uv run python -m intake_agent --voice

PORT ?= 8000
STARTS ?= 1000
web: ## Web demo on http://localhost:8000 (offline Fakes by default; STARTS=1000 conversations/day; hosted: see docs/running.md)
	INTAKE_WEB_STARTS_PER_DAY=$(STARTS) uv run uvicorn --factory intake_agent.web.composition:local_app --port $(PORT) --reload --reload-dir src

deploy: ## Deploy the committed HEAD to Vercel production (git-free export; see docs/running.md)
	./scripts/deploy.sh

ONLY ?=
demo: ## Record the demo conversations by voice on the local stack, build public/demo/ (macOS: say, ffmpeg, Ollama; ONLY=name to redo one)
	INTAKE_USE_FAKES=false INTAKE_LLM_PROVIDER=ollama uv run python -m intake_agent.demo --work build/demo --site public/demo $(if $(ONLY),--only $(ONLY))
	uv run scripts/make_demo.py build/demo/timeline.json public/demo

N ?= 3
CHANNEL ?= both
scenarios: ## Replay the PRD scenarios N times on the real local models, print the table (N=3 CHANNEL=both|text|voice)
	INTAKE_USE_FAKES=false uv run python -m intake_agent.scenarios --runs $(N) --channel $(CHANNEL)

SUITE ?=
MODELS ?=
STT_MODELS ?=
RUNS ?= 1
eval: ## Eval suites on the real local models -> docs/evals/ (SUITE="language multiturn memory" MODELS="qwen3:8b qwen3:4b" STT_MODELS="small base" RUNS=3)
	INTAKE_USE_FAKES=false uv run python -m intake_agent.evals --runs $(RUNS) $(if $(SUITE),--suite $(SUITE)) $(if $(MODELS),--models $(MODELS)) $(if $(STT_MODELS),--stt-models $(STT_MODELS))

acceptance: ## Every requirement and use case through the web API -> docs/acceptance/ (URL=http://localhost:8000 OUT=docs/acceptance/local CASES=all|live|names; PASSWORD_FILE and PAUSE=60 for the live demo)
	uv run python scripts/acceptance.py --base-url $(or $(URL),http://localhost:8000) --cases $(or $(CASES),all) --out $(or $(OUT),docs/acceptance/local) $(if $(PASSWORD_FILE),--password-file $(PASSWORD_FILE)) $(if $(PAUSE),--pause $(PAUSE))

check: ## Green gate: format check + lint + typecheck
	uv run ruff format --check src tests api proxy.py scripts/acceptance.py
	uv run ruff check src tests api proxy.py scripts/acceptance.py
	uv run ty check src tests api proxy.py scripts/acceptance.py

format: ## Auto-format + autofix lint
	uv run ruff format src tests api proxy.py scripts/acceptance.py
	uv run ruff check --fix src tests api proxy.py scripts/acceptance.py

lint: ## Lint only
	uv run ruff check src tests api proxy.py scripts/acceptance.py

typecheck: ## Type-check only
	uv run ty check src tests api proxy.py scripts/acceptance.py

test: test-unit ## Default test lane (hermetic unit tests)

test-unit: ## Hermetic tests: Fake adapters, no network, no keys
	uv run pytest tests/unit -q

test-integration: ## Real local models (Ollama LLM, Whisper STT, Kokoro TTS); needs them installed
	uv run pytest tests/integration -q -m integration

test-e2e: ## Browser end-to-end tests of the web page on a local offline server (Playwright + Chromium)
	uv run playwright install chromium
	uv run pytest tests/e2e -q -m e2e

test-live: ## Smoke test of the deployed demo: password asked, /api/health; the page too with INTAKE_LIVE_PASSWORD set (no conversation turns)
	uv run pytest tests/e2e -q -m live

PG_CONTAINER ?= intake-memory-pg
PG_PORT ?= 55432
test-postgres: ## Postgres stores (memory, rate limit, stats) against a throwaway Postgres in Docker (TASK-024, 033; PG_CONTAINER= PG_PORT=)
	docker rm -f $(PG_CONTAINER) >/dev/null 2>&1 || true
	docker run -d --rm --name $(PG_CONTAINER) -e POSTGRES_USER=intake -e POSTGRES_PASSWORD=intake \
		-e POSTGRES_DB=memory -p $(PG_PORT):5432 postgres:17-alpine >/dev/null
	for i in $$(seq 60); do docker exec $(PG_CONTAINER) pg_isready -U intake -q 2>/dev/null && exit 0; sleep 1; done; \
		echo "Postgres did not start (disk full? try docker builder prune -f):"; \
		docker logs $(PG_CONTAINER) 2>&1 | tail -5; exit 1
	INTAKE_TEST_DATABASE_URL=postgresql://intake:intake@127.0.0.1:$(PG_PORT)/memory \
		uv run pytest tests/unit/test_memory_postgres.py tests/unit/test_web_postgres_stores.py -q; status=$$?; \
		docker rm -f $(PG_CONTAINER) >/dev/null; exit $$status

docker-test: ## Green gate (check + unit tests) inside a clean container
	docker compose run --rm --build test

docker-test-integration: ## Integration lane in a container; Ollama runs on the host
	docker compose run --rm --build integration

next-task: ## Show the next unblocked task in .tasks/
	@bash .agents/scripts/next-task.sh

run-tasks: ## Run all pending tasks, fresh CLI context each (CLI=claude|codex)
	@bash .agents/scripts/run-tasks.sh
