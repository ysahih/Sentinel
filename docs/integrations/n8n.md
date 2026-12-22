# Automating Sentinel with n8n

Four [n8n](https://n8n.io) workflows connect Sentinel to an inbox, a spreadsheet, a chat and a weekly email. They run on n8n Community Edition, self-hosted in Docker next to Sentinel, and every external service they use has a free option. Each workflow also has a test mode that needs no external account at all.

| Workflow | What it does |
|---|---|
| **W1 · Inbox to Sentinel** | Reads attachments from a mailbox over IMAP, routes each one to a pack and document type, sends it through Sentinel's signed webhook, waits for processing and posts the alerts it raised to Discord or Slack. |
| **W2 · Incident to agent with approval** | A new row in a Google Sheet starts an agent run. When the agent proposes a write action, the approval request goes to the chat with Approve and Reject links; the decision is relayed to Sentinel, and the outcome goes back to the row and the chat. |
| **W3 · Weekly digest** | Every Monday at 08:30 (Europe/Paris), per pack: new documents, open alerts by severity, and a grounded answer with its citations, sent by email or posted to the chat. |
| **W4 · Chat agent using Sentinel over MCP** | n8n's AI Agent with a local Ollama model, using the tools Sentinel exposes on its MCP endpoint. |

The workflow files, credential stubs and tooling are in [`integrations/n8n`](../../integrations/n8n/), with a screenshot of each canvas. The design choices are in [ADR 0006](../adr/0006-n8n-integration.md).

```mermaid
flowchart LR
    subgraph External[Free external services, optional]
        MAIL[Mailbox, IMAP]
        SHEET[Google Sheet]
        CHAT[Discord or Slack webhook]
        SMTP[SMTP]
    end
    subgraph N8N[n8n, Docker, localhost:5678]
        W1[W1 inbox]
        W2[W2 incident and approval]
        W3[W3 digest]
        W4[W4 MCP agent]
        T[Test webhooks, X-Test-Token]
    end
    subgraph S[Sentinel API]
        WH[Signed document webhook]
        API[Jobs, alerts, documents, chat]
        RUN[Agent runs and approvals]
        MCP[MCP endpoint]
    end
    OLL[Ollama, local]
    MAIL --> W1 -->|HMAC signed| WH
    W1 -->|operator token| API
    W1 --> CHAT
    SHEET --> W2 -->|operator token| RUN
    W2 -->|approval links| CHAT
    CHAT -.->|a person clicks| W2
    W2 -->|approver token| RUN
    W2 --> SHEET
    W3 -->|operator token| API
    W3 --> SMTP
    W3 --> CHAT
    W4 -->|operator token| MCP
    W4 --> OLL
    T -.-> W1 & W2 & W3 & W4
```

## Setup (under 10 minutes)

You need Docker, [uv](https://docs.astral.sh/uv/) and a model for Sentinel, as in [local development](../../README.md#local-development): Ollama with `qwen2.5:7b-instruct` and `bge-m3`, or a free Gemini key.

1. Start Sentinel and n8n. `make n8n-up` creates `.env` from `.env.example` if needed and fills in what is missing: the n8n encryption key, the test-webhook token, the webhook secret shared with Sentinel, and two Sentinel API tokens for n8n (see [roles](#roles-and-tokens)). It never changes a value that is already set.

   ```bash
   make n8n-up
   docker compose exec api python -m app.cli ingest-samples   # sample documents for both packs
   ```

2. Import the credentials and workflows. Credentials are filled from `.env`; the four main workflows are published.

   ```bash
   make n8n-import
   ```

3. Open <http://localhost:5678> and create the local owner account (it stays on your machine).

4. Try the test modes. They answer the HTTP request with what the live workflow would send.

   ```bash
   TOKEN=$(sed -n "s/^N8N_TEST_WEBHOOK_TOKEN='\(.*\)'/\1/p" .env)
   # W1: one attachment, routed by its subject
   curl -s localhost:5678/webhook/sentinel/w1-test -H "X-Test-Token: $TOKEN" -H 'content-type: application/json' \
     -d '{"message_id":"<demo-1@example.com>","from":"oncall@example.com","subject":"Postmortem PM-2026-900",
          "filename":"PM-2026-900.md","content_base64":"'"$(printf 'incident_id: PM-2026-900\nseverity: SEV1\nservice: payments-gateway\n' | base64)"'"}'
   # W2: answers with the approval request; open approve_url in a browser to decide
   curl -s localhost:5678/webhook/sentinel/w2-test -H "X-Test-Token: $TOKEN" -H 'content-type: application/json' \
     -d '{"incident_id":"PM-2026-034","pack":"it-ops"}'
   # W3: the digest as JSON, with its HTML and text versions
   curl -s -X POST localhost:5678/webhook/sentinel/w3-test -H "X-Test-Token: $TOKEN"
   # W4: needs Ollama
   curl -s localhost:5678/webhook/sentinel/w4-test -H "X-Test-Token: $TOKEN" -H 'content-type: application/json' \
     -d '{"question":"Which runbook covers database pool exhaustion?"}'
   ```

   With a local model, W2 takes a few minutes to reach the approval request and W3 about a minute.

5. For the live triggers, fill in the [credentials](#free-credentials) you want in `.env`, run `make n8n-import` again, and activate *W1 · Inbox trigger (IMAP)* or *W2 · Incident sheet (Google)* in the editor.

`make n8n-down` stops everything. After editing a workflow in the editor, `make n8n-export` writes it back to `integrations/n8n/workflows/`, without instance state, and checks it for secrets.

### Settings

All in `.env`, read by Docker Compose; `.env.example` lists them with comments.

| Variable | Default | Used for |
|---|---|---|
| `N8N_PORT` | 5678 | Editor and webhooks, bound to 127.0.0.1 |
| `N8N_WEBHOOK_URL` | `http://localhost:5678/` | Base of webhook and approval-link URLs |
| `N8N_SENTINEL_URL` | `http://api:8000` | How n8n reaches Sentinel; `http://host.docker.internal:8000` when the API runs with `uv run` |
| `N8N_SENTINEL_PUBLIC_URL` | `http://localhost:8000` | Sentinel's address in links sent to people |
| `N8N_NOTIFY_CHANNEL` | `discord` | `discord` or `slack` |
| `N8N_NOTIFY_WEBHOOK_URL` | empty | Incoming-webhook URL of the chat; empty means no chat messages |
| `N8N_APPROVAL_TIMEOUT_MINUTES` | 60 | W2 rejects the proposed action after this delay |
| `N8N_INCIDENT_SHEET_ID`, `N8N_INCIDENT_SHEET_NAME` | empty, `Incidents` | W2's spreadsheet and tab |
| `N8N_DIGEST_EMAIL_TO`, `N8N_DIGEST_EMAIL_FROM` | empty | W3 sends email when set, otherwise posts to the chat |
| `N8N_OLLAMA_URL` | `http://host.docker.internal:11434` | W4's model server |

Routing rules (W1) and digest questions (W3) are tables at the top of the **Route to pack** and **Digest settings** Code nodes.

## Free credentials

Each live service is optional. Credentials are referenced by name in the workflows; their values come from `.env` at import time and are stored encrypted in n8n, never in the repository.

### Mailbox over IMAP (W1)

Any IMAP mailbox works. With Gmail:

1. Turn on 2-Step Verification for the Google account (required for app passwords).
2. Create an app password at <https://myaccount.google.com/apppasswords>.
3. Set `N8N_IMAP_USER` (the address) and `N8N_IMAP_PASSWORD` (the app password). `N8N_IMAP_HOST` defaults to `imap.gmail.com`.

A dedicated mailbox is safer than a personal one: the trigger marks the mail it reads as read.

### Discord or Slack webhook (W1, W2, W3)

- **Discord**: channel settings, *Integrations*, *Webhooks*, *New Webhook*, *Copy Webhook URL*.
- **Slack**: create an app at <https://api.slack.com/apps>, turn on *Incoming Webhooks*, *Add New Webhook to Workspace*, pick a channel, copy the URL; set `N8N_NOTIFY_CHANNEL=slack`.

Put the URL in `N8N_NOTIFY_WEBHOOK_URL`. Both are free. The URL is a secret: anyone holding it can post to the channel.

### Google Sheets with OAuth (W2)

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project (no billing account is needed) and enable the **Google Sheets API** and the **Google Drive API**.
2. Configure the OAuth consent screen as *External*, in testing mode, and add your own address as a test user.
3. Create an OAuth client ID of type *Web application* with the redirect URI `http://localhost:5678/rest/oauth2-credential/callback`.
4. Set `N8N_GOOGLE_CLIENT_ID` and `N8N_GOOGLE_CLIENT_SECRET`, run `make n8n-import`, then open the credentials *Incident sheet (Google)* and *Incident sheet trigger (Google)* in the editor and click **Sign in with Google**.
5. Create a sheet with a tab `Incidents` and the columns `incident_id`, `pack`, `task`, `status`, `decision`, `summary`, `citations`, `run_url`. Set `N8N_INCIDENT_SHEET_ID` to the id in its URL.

Google expires refresh tokens of apps in testing mode after 7 days; sign in again when the trigger stops.

### SMTP (W3)

With Gmail, use an app password as for IMAP: `N8N_SMTP_USER`, `N8N_SMTP_PASSWORD`, and `N8N_DIGEST_EMAIL_TO` (and optionally `N8N_DIGEST_EMAIL_FROM`). `N8N_SMTP_HOST` defaults to `smtp.gmail.com` on port 465. Without `N8N_DIGEST_EMAIL_TO`, the digest goes to the chat.

## Roles and tokens

n8n holds two Sentinel API tokens, created by `make n8n-up`. Sentinel stores only their hashes, in `SENTINEL_API_TOKENS`.

| n8n credential | Token name | Role | Used by |
|---|---|---|---|
| Sentinel operator | `n8n-operator` | operator | W1 (jobs, alerts), W2 (starting and reading runs), W3 (questions, alerts, documents), W4 (MCP) |
| Sentinel approver | `n8n-approver` | approver | W2 only, to relay a decision a person made |

W1 sends documents without a token: its requests are signed with `SENTINEL_WEBHOOK_SECRET`, which n8n and Sentinel share. The operator token cannot approve: Sentinel answers 403, and a test (`tests/integration/test_security.py`) proves it with the tokens `make n8n-up` creates.

If `.env` had no token before, `make n8n-up` also sets `SENTINEL_ANONYMOUS_ROLE=approver` so that local use without a token keeps working. Remove that line, and give people their own tokens (`uv run python -m app.cli new-token <name> <role>`), before exposing Sentinel beyond your machine.

To rotate a token, delete its variable and its entry in `SENTINEL_API_TOKENS`, then run `make n8n-up` and `make n8n-import`.

## Security notes

- **Nothing secret in the repository.** Workflows name credentials only; credential stubs hold `${VARIABLE}` placeholders. `python -m integrations.n8n check` fails CI, and `make n8n-export`, on anything that looks like a token, a webhook URL, an email address, a host outside the local ones, or a credential without a stub.
- **The editor is local.** n8n listens on 127.0.0.1 only. Its encryption key reaches the container as a file (a Compose secret), not an environment variable.
- **Workflows can read n8n's environment.** The Code nodes read `SENTINEL_URL`, `SENTINEL_WEBHOOK_SECRET` and the settings above from `$env`, so anyone who can edit workflows can read the webhook secret. Give editor accounts only to people you would give that secret to.
- **Test webhooks are protected** by the `X-Test-Token` header; without it n8n answers 403.
- **Approval links decide for whoever opens them.** Each link carries a signature that n8n creates for that one execution; a modified link gets 401 and a second click gets 409. Anyone who can read the chat channel can approve, so the channel is the boundary. Sentinel records the reviewer as `n8n-approver`, not as the person who clicked. A decision that needs a named reviewer belongs in Sentinel's own interface, where each approver has a token.
- **Link previews do not approve.** The wait node ignores bots, so Discord's and Slack's link unfurling cannot trigger a decision. The same rule blocks `curl`'s default user agent.
- **No decision means rejection.** After `N8N_APPROVAL_TIMEOUT_MINUTES`, W2 rejects the action, and the run ends without it.
- **Approval links must be reachable.** They use `N8N_WEBHOOK_URL`, which is `localhost` by default, so they only work on the machine running n8n. To approve from a phone, publish n8n behind HTTPS (for example a free Cloudflare quick tunnel, `cloudflared tunnel --url http://localhost:5678`), set `N8N_WEBHOOK_URL` to that address and `N8N_SECURE_COOKIE=true`. That also exposes the editor's login page.
- **Redelivered email is not indexed twice.** W1's `Idempotency-Key` is the message id and file name. Sentinel returns the original job for a repeated key, even if that job failed; to retry a failed document, send it in a new message.

## Testing

- `make test` includes the static checks of the workflow files (`tests/unit/test_n8n_checks.py`).
- `make n8n-e2e` starts Postgres and n8n in a separate Compose project, Sentinel with a scripted model, and a local server as the chat webhook, then runs `tests/n8n_e2e`: W1 sent twice is indexed once and its alert reaches the chat; W2 is approved and then rejected from the chat links; W3's digest covers both packs with citations. It removes everything afterwards. CI runs it on every pull request.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| A test webhook answers 404 | The workflow is not published. Importing unpublishes workflows: run `make n8n-import`, which publishes them again, and wait a few seconds. |
| A test webhook answers 403 | The `X-Test-Token` header is missing or differs from `N8N_TEST_WEBHOOK_TOKEN`. |
| An approval link answers 403 | The request came from a bot user agent (`curl` included). Open it in a browser, or pass a browser user agent with `-A`. |
| An approval link answers 409 | The execution already ended: someone decided, or the timeout rejected it. |
| Sentinel answers 401 to n8n | The API was started before the tokens existed. `make n8n-up` restarts it with the new `SENTINEL_API_TOKENS`. |
| W1 reports "Request failed" with 404 | Sentinel's webhooks are off: `SENTINEL_WEBHOOK_SECRET` is not set for the API. Run `make n8n-up`. |
| W1 reports "Processing failed" for a redelivered email | The first delivery failed and Sentinel returns that job for the same key. Send the attachment in a new message. |
| n8n does not start: "Mismatching encryption keys" | The n8n volume was created with another `N8N_ENCRYPTION_KEY`. Restore the old key, or stop n8n and delete its data with `docker volume rm sentinel_n8ndata` (the volume is named after the Compose project, the folder name by default). |
| Publishing fails: credential not found | The credential stubs were not imported. Run `make n8n-import`. |
| W4 fails to reach `/mcp` (421) | The host n8n uses is not in `SENTINEL_MCP_ALLOWED_HOSTS`. The compose default allows `api:*`; add yours if `N8N_SENTINEL_URL` differs. |
| W4 cannot reach Ollama | Check `N8N_OLLAMA_URL`. On Linux, Ollama listens on 127.0.0.1 by default; start it with `OLLAMA_HOST=0.0.0.0`. |
| W3 answers are missing for some packs | The chat endpoint is rate-limited per token (`SENTINEL_RATE_LIMIT_PER_MINUTE`, default 30). |
