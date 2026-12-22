.PHONY: install lint format typecheck test test-unit cov audit up down migrate corpus seed worker eval eval-report web web-dev e2e n8n-up n8n-down n8n-import n8n-export n8n-e2e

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
	uv export --frozen --no-dev --no-hashes --no-emit-project | uvx pip-audit --strict -r /dev/stdin --ignore-vuln CVE-2026-137940  # see ci.yml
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

# n8n automation profile (docs/integrations/n8n.md)
COMPOSE_N8N = docker compose --profile automation
# Published after import, so their test-mode webhooks answer. The live triggers (IMAP, Google
# Sheets) stay inactive until their credentials are filled in.
N8N_PUBLISHED = sentinelW1Inbox sentinelW2Agent sentinelW3Digest sentinelW4Mcp

n8n-up:
	uv run python -m integrations.n8n env
	$(COMPOSE_N8N) up -d --build --wait

n8n-down:
	$(COMPOSE_N8N) down

# Credential values go from .env to the container through a pipe, never to a file on the host.
# n8n's own (encrypted) export tells which credentials exist already.
n8n-import:
	$(COMPOSE_N8N) exec -T n8n n8n export:credentials --all 2>/dev/null \
	  | uv run python -m integrations.n8n credentials | $(COMPOSE_N8N) exec -T n8n sh -c \
	  'umask 077; cat > /tmp/credentials.json; n8n import:credentials --input=/tmp/credentials.json; s=$$?; rm -f /tmp/credentials.json; exit $$s'
	$(COMPOSE_N8N) exec -T n8n sh -c \
	  'if ls /workflows/*.json >/dev/null 2>&1; then n8n import:workflow --separate --input=/workflows; else echo "no workflows to import"; fi'
	$(COMPOSE_N8N) exec -T n8n sh -c 'for id in $(N8N_PUBLISHED); do n8n publish:workflow --id=$$id || exit 1; done'

n8n-export:
	$(COMPOSE_N8N) exec -T n8n sh -c \
	  'rm -rf /tmp/export && n8n export:workflow --all --separate --output=/tmp/export >/dev/null && tar -C /tmp/export -cf - . && rm -rf /tmp/export' \
	  | uv run python -m integrations.n8n export
	uv run python -m integrations.n8n check

# The workflows' test modes in a throwaway n8n, against Sentinel with a scripted model.
n8n-e2e:
	integrations/n8n/e2e.sh
