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
