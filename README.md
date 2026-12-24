# Sentinel

Sentinel reads an organisation's documents and works with them. It answers questions in French or English from those documents only, with quotes that are checked against the source. It extracts fields from each new document and raises alerts on them. It also runs an agent whose changes wait for a person to approve them.

**Live demo:** [sentinel-75wy.onrender.com/ui](https://sentinel-75wy.onrender.com/ui/). Visitors can ask questions and browse documents and alerts; uploads, agent tasks and approvals need a token. It runs on free tiers (Render, Neon, Gemini), so the first visit after 15 idle minutes waits about a minute, and questions fail when the shared Gemini quota runs out. See [deployment](docs/deploy.md).

Everything specific to a domain lives in a **pack**: a folder that declares document types, the fields to extract, alert rules, tools and an evaluation set. The core never mentions a domain. Two packs ship with it: IT operations (runbooks, postmortems, SLO policies) and QHSE (procedures, incident reports, audits), both with synthetic documents.

- **Grounded answers.** Hybrid search (pgvector and Postgres full-text, fused by rank) feeds a model that must cite. Each quote is verified against the passage it claims to come from. When the documents do not answer, Sentinel says so.
- **Agent with approval.** A LangGraph agent plans, calls the pack's tools and verifies its answer. Write tools pause the run until an approver accepts or rejects the exact arguments. Runs survive restarts.
- **Automatic processing.** Uploads, a watched folder or signed webhooks feed a Postgres job queue. Each document is indexed, its fields are extracted, and the pack's alert rules are checked.
- **MCP server.** Pack tools, grounded answers and agent runs are available to MCP clients over stdio and HTTP.
- **Automations with n8n.** Self-hosted n8n workflows send mail attachments to Sentinel, start agent runs from a spreadsheet with approval from a chat link, email a weekly digest, and give n8n's AI agent Sentinel's MCP tools.
- **Measured.** Every pack ships 40 golden items. The scores below come from committed result files, for a local model and a free hosted one.
- **Free to run.** Local models through Ollama, or the Gemini free tier; Postgres; no paid service.

```mermaid
flowchart LR
    subgraph In[Documents]
        U[Upload / UI] --> Q
        W[Signed webhook] --> Q
        F[Watched folder] --> Q
    end
    Q[(Job queue)] --> I[Ingest: parse, chunk, embed]
    I --> X[Extract fields] --> R[Alert rules]
    I --> DB[(Postgres + pgvector)]
    X --> DB
    R --> DB
    DB --> S[Hybrid search]
    S --> A[Grounded answers]
    S --> G[Agent] -->|write tools| H{Human approval}
    P[[Pack: types, schema, rules, tools, prompts, evals]] -.-> I & X & R & G
    A & G --> API[REST API, web UI, MCP]
```

Documentation: [writing a pack](docs/writing-a-pack.md), [n8n automations](docs/integrations/n8n.md), [security](docs/security.md), [personal data](docs/rgpd.md) (French), [deployment](docs/deploy.md), [evaluation results](docs/evals.md) and [method](docs/evals-method.md), and the architecture decisions in [docs/adr](docs/adr/).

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

## Web interface

The API serves the interface at <http://localhost:8000/ui/> once it is built (`make web`; the Docker image builds it). Pick a pack, then:

- **Ask**: answers with numbered markers; the quoted passage for each marker sits in the margin next to the answer.
- **Documents**: upload PDF, DOCX or Markdown files and see the fields extracted from them.
- **Agent**: start a task, follow each step, and approve or reject proposed actions.
- **Alerts**: acknowledge or resolve alerts raised by rules or by approved agent actions.
- **Insights**: over 7, 30 or 90 days, the share of agent runs that complete, answers backed by evidence, actions a person approved or rejected, median model time, and open alerts. The same numbers come from `GET /packs/<pack>/insights?days=30`, which returns counts only.

For development, `make web-dev` serves it with hot reload on port 5173 and proxies API calls to port 8000. Browser tests (`make e2e`, Playwright) start their own backend with a scripted model and a separate `sentinel_e2e` database, so they need Postgres but no model.

## Automatic processing and alerts

New documents can also arrive without a manual upload. Every document, whatever its source, is indexed, its fields are extracted, and the pack's alert rules (`match`, `threshold`, `recurrence`) are checked against them.

- **Signed webhooks**: `POST /packs/<pack>/webhooks/documents` with a JSON body `{"filename", "document_type", "content_base64"}` and three headers: `Idempotency-Key`, `X-Sentinel-Timestamp` (Unix seconds) and `X-Sentinel-Signature: sha256=<hex HMAC-SHA256 of "<timestamp>.<body>">`. Requests outside a 5-minute window are refused. Retries with the same key return the original job (200 instead of 202). Webhooks stay disabled until `SENTINEL_WEBHOOK_SECRET` is set.
- **Watched folder**: files dropped in `<SENTINEL_WATCH_DIR>/<pack>/<document_type>/` are queued once they stop changing.
- **Worker**: `python -m app.worker` (the Compose `worker` service watches `./inbox`), or `SENTINEL_WORKER_EMBEDDED=true` to run it inside the API. Jobs are retried with backoff when a model provider fails.

```bash
body='{"filename":"note.md","document_type":"postmortem","content_base64":"'$(base64 < note.md)'"}'
ts=$(date +%s)
sig=$(printf '%s.%s' "$ts" "$body" | openssl dgst -sha256 -hmac "$SENTINEL_WEBHOOK_SECRET" | cut -d' ' -f2)
curl -X POST localhost:8000/packs/it-ops/webhooks/documents -H 'content-type: application/json' \
  -H "Idempotency-Key: delivery-42" -H "X-Sentinel-Timestamp: $ts" -H "X-Sentinel-Signature: sha256=$sig" \
  -d "$body"
curl localhost:8000/jobs/<job id>                       # queued -> running -> succeeded
curl 'localhost:8000/packs/it-ops/alerts?status=open'   # PATCH /alerts/<id> to acknowledge or resolve
```

Design notes: [ADR 0005](docs/adr/0005-postgres-job-queue.md).

## Agent

Each pack exposes its own tools plus three core ones (`search_documents`, `get_document`, `create_alert`). Write tools pause the run until a human approves them.

```bash
curl -X POST localhost:8000/packs/it-ops/agent/runs -H 'content-type: application/json' \
  -d '{"task": "Compare incident PM-2026-034 with runbook RB-001 and raise an alert if steps were missed", "wait": true}'
# -> status "awaiting_approval" with the proposed create_alert call
curl -X POST localhost:8000/agent/runs/<id>/approval -H 'content-type: application/json' \
  -d '{"approved": true, "wait": true}'
curl localhost:8000/agent/runs/<id>   # steps, tool calls, tokens, latency, cost (always 0)
```

Design notes: [ADR 0003](docs/adr/0003-langgraph-agent.md).

## MCP server

The same tools are available to MCP clients, named `<pack>__<tool>` (for example `it-ops__check_slo_breach`). Each pack also gets `<pack>__ask` (a grounded answer with verified citations) and `<pack>__run_agent`, and there is a global `get_agent_run`. Documents are exposed as `sentinel://<pack>/documents/<id>` resources.

Write tools are not exposed directly. They run only inside agent runs, and a human approves them in Sentinel.

- **stdio**: `uv run python -m app.mcp`. Example client config:

  ```json
  {
    "mcpServers": {
      "sentinel": {
        "command": "uv",
        "args": ["--directory", "/path/to/Sentinel", "run", "python", "-m", "app.mcp"]
      }
    }
  }
  ```

- **Streamable HTTP**: `http://localhost:8000/mcp`, served by the API. It runs stateless with JSON responses and DNS-rebinding protection; allowed hosts are set with `SENTINEL_MCP_ALLOWED_HOSTS`.

## Automation (n8n)

`make n8n-up && make n8n-import` starts a pinned, self-hosted n8n next to Sentinel, bound to localhost, and loads four workflows: inbox to Sentinel (W1), incident to agent with approval in chat (W2), a weekly digest (W3), and an n8n AI agent using Sentinel over MCP (W4).
Each has a test mode that needs no external account; live triggers use free services (IMAP, Google Sheets, Discord or Slack webhooks, SMTP).
n8n uses an operator token for its own calls and an approver token only to relay a person's decision; nothing secret is stored in the workflow files, and CI checks that.
Setup, credentials, security notes and troubleshooting: [docs/integrations/n8n.md](docs/integrations/n8n.md) ([ADR 0006](docs/adr/0006-n8n-integration.md)).

![W2: an approval from a chat link, relayed to Sentinel by n8n](docs/media/n8n-w2-approval.gif)

## Security

Access is controlled with bearer tokens. The server stores only their hashes. There are three roles: viewer (read and ask), operator (upload, start agent runs) and approver (approve write actions). Approvals record who made them. With no tokens configured, local development stays open; with `SENTINEL_ENV=prod`, the server refuses to start without access control.

```bash
uv run python -m app.cli new-token ana approver   # prints the token once, and its config entry
curl -H "Authorization: Bearer <token>" localhost:8000/auth/me
```

Other controls:

- rate limits on the model endpoints;
- security headers and a CSP for the web interface;
- a check that withholds answers repeating the model's instructions;
- a `changes` list on every agent run, built from what actually ran;
- limits on DOCX expansion and PDF size;
- `pip-audit` and `npm audit` in CI.

The threat model and the known gaps are in [docs/security.md](docs/security.md).

## Personal data (GDPR)

- **Masking.** With a hosted model, emails, phone numbers, IBANs, French social security numbers and card numbers are replaced by placeholders before the request and restored in the answer. Citations are still verified against the real text. Local models see the original, because nothing leaves the deployment.
- **Access and erasure.** Find every document and agent run that mentions a person, then erase a document with all its copies in one transaction. The receipt names no one, and the same file is refused afterwards.
- **Retention.** Finished agent runs and jobs can expire after a set number of days.

Names and postal addresses are not detected. The guide for deployments in France is in French: [docs/rgpd.md](docs/rgpd.md). Design notes: [ADR 0007](docs/adr/0007-privacy.md).

## Evaluation

Each pack ships 40 golden items (questions, questions that must be refused, agent tasks, extraction checks), scored without an LLM judge. Results from the 2026-12-12 runs, and 2026-12-14 for the Gemini agent column (Recall@8 with local bge-m3 embeddings for hybrid retrieval, accuracy for QA, success rate for agent tasks):

| Pack | Model | Retrieval | QA | Agent | Extraction |
|---|---|---|---|---|---|
| it-ops | qwen2.5:7b (local) | 1.0 | 0.92 | 0.88 | 1.0 |
| it-ops | gemini-3.5-flash-lite (free tier) | 1.0 | 1.0 | 1.0 | 1.0 |
| qhse | qwen2.5:7b (local) | 0.95 | 0.92 | 0.88 | 1.0 |
| qhse | gemini-3.5-flash-lite (free tier) | 0.95 | 0.92 | 1.0 | 1.0 |

Small sets (8 agent tasks per pack), synthetic corpora: see [the analysis](docs/evals.md), [all tables](docs/eval-results.md) and [the method](docs/evals-method.md). Reproduce with `make eval PACK=it-ops` and `make eval-report`.

## Quality checks

```bash
make lint typecheck     # ruff + mypy --strict
make test               # unit + integration (integration tests start Postgres via testcontainers)
make cov                # with coverage
make audit              # pip-audit and npm audit
```

## License

MIT
