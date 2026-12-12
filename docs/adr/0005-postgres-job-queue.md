# ADR 0005: A PostgreSQL job queue for background processing

- Status: accepted
- Date: 2026-12-12

## Context

New documents arrive from signed webhooks and from a watched folder. Processing one (parse, chunk, embed, extract fields, check alert rules) takes seconds to minutes with a local model, so it cannot run inside the webhook request. Webhook senders retry, and several deliveries of the same event can arrive at once, so enqueueing must be idempotent. The project must cost nothing to run, and the free hosting targets run a single container next to a managed PostgreSQL.

Throughput needs are small. The bottleneck is model inference, which runs a few documents per minute, not the queue.

## Decision

Jobs live in a `jobs` table in the existing database:

- **Idempotent enqueue.** `INSERT ... ON CONFLICT (pack, dedup_key) DO NOTHING`. A webhook's key is its `Idempotency-Key` header; a watched file's key is its content hash and path. Concurrent identical deliveries race on the unique constraint, exactly one insert wins, and every caller gets the same job back. Reusing a key with a different body is refused with 409.
- **Claims.** Workers take the oldest due job with `SELECT ... FOR UPDATE SKIP LOCKED`, so several workers never take the same job and never block each other.
- **Leases and retries.** A claimed job records `locked_at`; a job still `running` after the lease (`SENTINEL_WORKER_LEASE_S`) is taken back, which covers a worker that crashed mid-job. Provider failures are retried with exponential backoff up to `max_attempts`. Invalid input (unsupported file, undeclared document type) fails at once.
- **Processes.** `python -m app.worker` runs the worker as its own process (the Compose `worker` service). `SENTINEL_WORKER_EMBEDDED=true` runs the same loop inside the API process instead, for single-container deployments.
- **Folder watch.** The worker polls `SENTINEL_WATCH_DIR` (`<pack>/<document_type>/<file>`) rather than using filesystem events, which do not work reliably on mounted volumes. A file is only picked up once its size and modification time are unchanged between two scans.

Alert rules run on the same path for every document, whether it arrives by upload, webhook, folder or the seed command. A partial unique index on `(rule_id, document_id)` guarantees that re-processing a document never raises the same rule alert twice.

## Alternatives considered

- **Celery or RQ with Redis**: mature, but a second datastore to host (no suitable free managed tier), and enqueueing would not share a transaction with the idempotency record.
- **arq / Dramatiq**: same Redis dependency.
- **FastAPI `BackgroundTasks`**: no persistence; a restart loses queued work, and there is no retry or deduplication across processes.
- **A managed queue (SQS, Pub/Sub, Cloud Tasks)**: needs a cloud account with billing enabled, which conflicts with the zero-cost constraint.

## Consequences

- No new infrastructure, and job state can be queried with SQL and joined with documents.
- Polling adds up to `SENTINEL_WORKER_POLL_INTERVAL_S` of latency, which is small next to inference time.
- A PostgreSQL queue suits this volume (hundreds of jobs a day). At thousands of jobs per second, a dedicated broker would be the better choice.
- Webhook bodies carry the file inline (base64), capped at the upload limit. Fetching from URLs is deliberately not supported, because a server that fetches arbitrary URLs invites SSRF.
