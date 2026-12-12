.PHONY: install lint format typecheck test test-unit cov audit up down migrate corpus seed worker eval eval-report web web-dev e2e

install:
	uv sync
	uv run pre-commit install

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

test:
	uv run pytest

test-unit:
	uv run pytest -m "not integration"

cov:
	uv run pytest --cov --cov-report=term --cov-report=xml

audit:
	uv export --frozen --no-dev --no-hashes --no-emit-project | uvx pip-audit --strict -r /dev/stdin
	cd web && npm audit --audit-level=moderate

up:
	docker compose up --build -d

down:
	docker compose down

migrate:
	uv run alembic upgrade head

corpus:
	uv run python scripts/render_corpus.py

seed:
	uv run python -m app.cli ingest-samples

worker:
	uv run python -m app.worker

PACK ?= it-ops

eval:
	uv run python -m app.evals run --pack $(PACK)

eval-report:
	uv run python -m app.evals report > docs/eval-results.md

web:
	cd web && npm ci && npm run build

web-dev:
	cd web && npm run dev

e2e:
	cd web && npx playwright test
