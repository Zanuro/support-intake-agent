# Test/runtime image: the same gate as CI (`make check && make test`) in a clean Linux container.
# Voice (mic/speaker) stays on the host; the LLM runtime (Ollama) is reached on the host via
# host.docker.internal for the integration lane.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /uvx /bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends make \
    && rm -rf /var/lib/apt/lists/*

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_NO_SYNC=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first (cached layer), project second.
COPY pyproject.toml uv.lock README.md ./
RUN UV_COMPILE_BYTECODE=1 uv sync --locked --extra local --no-install-project

COPY . .
RUN uv sync --locked --extra local

CMD ["sh", "-c", "make check && make test"]
