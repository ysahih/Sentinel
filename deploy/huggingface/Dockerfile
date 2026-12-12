# Image for the public demo on a Hugging Face Space (free CPU tier).
# One container: the API and web interface, plus Ollama serving bge-m3 embeddings.
# Chat runs on Gemini's free tier; the database is an external Postgres (Neon).
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /srv
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY packs ./packs
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

FROM ollama/ollama:0.40.21 AS ollama
# CPU only: the GPU runtimes are several gigabytes the Space cannot use.
RUN rm -rf /usr/lib/ollama/cuda_* /usr/lib/ollama/rocm* /usr/lib/ollama/vulkan*

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 sentinel
COPY --from=ollama /usr/bin/ollama /usr/bin/ollama
COPY --from=ollama /usr/lib/ollama /usr/lib/ollama
WORKDIR /srv
COPY --from=builder --chown=sentinel:sentinel /srv /srv
COPY --from=web --chown=sentinel:sentinel /web/dist /srv/web/dist
COPY --chown=sentinel:sentinel deploy/huggingface/start.sh /srv/start.sh
USER sentinel
ENV PATH="/srv/.venv/bin:$PATH" PYTHONUNBUFFERED=1 \
    OLLAMA_MODELS=/home/sentinel/.ollama/models OLLAMA_HOST=127.0.0.1:11434
# The embedding model is baked into the image, so a restart does not download it again.
RUN (ollama serve >/tmp/ollama.log 2>&1 &) \
    && for _ in $(seq 60); do ollama list >/dev/null 2>&1 && break; sleep 1; done \
    && { ollama list >/dev/null 2>&1 || { cat /tmp/ollama.log; exit 1; }; } \
    && ollama pull bge-m3 \
    && rm -f /home/sentinel/.ollama/id_ed25519*
# Demo defaults. Secrets (database URL, Gemini key, tokens) are set in the Space settings.
ENV SENTINEL_ENV=prod \
    SENTINEL_ANONYMOUS_ROLE=viewer \
    SENTINEL_LLM_PROVIDER=gemini \
    SENTINEL_EMBEDDING_PROVIDER=ollama \
    SENTINEL_EMBEDDING_MODEL=bge-m3 \
    SENTINEL_OLLAMA_URL=http://127.0.0.1:11434 \
    SENTINEL_MCP_HTTP_ENABLED=false \
    SENTINEL_RATE_LIMIT_PER_MINUTE=10 \
    SENTINEL_LOG_LEVEL=INFO
EXPOSE 7860
CMD ["/srv/start.sh"]
