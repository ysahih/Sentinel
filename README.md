# Sentinel

Domain-agnostic document intelligence and agent platform: grounded answers with citations, approval-gated agents, MCP, and measured quality.

> Work in progress. The full README (demo, architecture, eval results) lands with v1.0.0.

## Local development

Requirements: [uv](https://docs.astral.sh/uv/), Docker.

```bash
make install            # deps + pre-commit hooks
docker compose up -d    # Postgres 16 + pgvector (host port 5433) and the API (port 8000)
curl localhost:8000/health/ready
```

Local models (free, run on a 16 GB MacBook) are served by [Ollama](https://ollama.com):

```bash
brew install ollama && brew services start ollama
ollama pull qwen2.5:7b-instruct   # chat, extraction, tool calling
ollama pull bge-m3                # multilingual FR/EN embeddings
make seed                         # ingest both packs' sample documents
```

Run the API outside Docker against the compose database:

```bash
cp .env.example .env
make migrate
uv run uvicorn app.main:create_app --factory --reload
```

## Quality checks

```bash
make lint typecheck     # ruff + mypy --strict
make test               # unit + integration (integration tests start Postgres via testcontainers)
make cov                # with coverage
```

## License

GPL-3.0
