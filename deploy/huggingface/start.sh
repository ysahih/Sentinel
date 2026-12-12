#!/bin/sh
# Entry point of the demo container: embeddings server, migrations, sample data, API.
set -e
ollama serve >/tmp/ollama.log 2>&1 &
for _ in $(seq 60); do ollama list >/dev/null 2>&1 && break; sleep 1; done
ollama list >/dev/null 2>&1 || { echo "ollama did not start:"; cat /tmp/ollama.log; exit 1; }
alembic upgrade head
# Idempotent: unchanged sample documents are skipped, so this is quick after the first boot.
python -m app.cli ingest-samples &
# Only the Space's proxy can reach the container, so its X-Forwarded-For is trusted; the
# rate limit then counts real client addresses.
exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 7860 \
    --proxy-headers --forwarded-allow-ips '*'
