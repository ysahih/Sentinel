.PHONY: install lint format typecheck test test-unit cov up down migrate corpus seed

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
