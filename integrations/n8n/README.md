# n8n workflows for Sentinel

Self-hosted n8n (Community Edition, pinned to 3.6.4) runs next to Sentinel under the Compose profile `automation`. Plain `docker compose up` does not start it.

```bash
make n8n-up       # fills in missing .env values, starts db, api, worker and n8n
make n8n-import   # imports the credential stubs and every workflow in workflows/
make n8n-export   # writes the workflows edited in n8n back to workflows/, sanitised
make n8n-down
```

The editor is at http://localhost:5678, bound to localhost only.

## Workflows

Each workflow has sticky notes on its canvas explaining each section, an error path that reports failures instead of dropping them, and a test mode that needs no external account: a webhook protected by the *n8n webhook token* header (`X-Test-Token`), answering with what the live version would send. When `N8N_NOTIFY_WEBHOOK_URL` is set, test runs also post to that chat; leave it empty and nothing leaves the machine.

| File | Workflow | Live trigger and output | Test mode |
|---|---|---|---|
| `w1-inbox-to-sentinel.json` | W1 · Inbox to Sentinel | called by the IMAP trigger; report to Discord or Slack | `POST /webhook/sentinel/w1-test` |
| `w1-inbox-trigger-imap.json` | W1 · Inbox trigger (IMAP) | new email; one W1 run per PDF, DOCX or Markdown attachment | (uses W1's) |
| `w2-incident-to-agent-with-approval.json` | W2 · Incident to agent with approval | called by the sheet workflow; approval and outcome in chat | `POST /webhook/sentinel/w2-test` |
| `w2-incident-sheet-google.json` | W2 · Incident sheet (Google) | new row starts W2; W2's outcome updates the row | (uses W2's) |
| `w3-weekly-digest.json` | W3 · Weekly digest | Monday 08:30 Europe/Paris; email over SMTP, else chat | `POST /webhook/sentinel/w3-test` |
| `w4-chat-agent-using-sentinel-over-mcp.json` | W4 · Chat agent using Sentinel over MCP | chat panel in the editor; tools from Sentinel's `/mcp` | `POST /webhook/sentinel/w4-test` |

### Canvases

**W1 · Inbox to Sentinel**: route, sign and submit one attachment, wait for processing, report the alerts.

![W1 canvas](screenshots/w1-inbox-to-sentinel.png)

**W1 · Inbox trigger (IMAP)**: one W1 run per attachment.

![W1 IMAP trigger canvas](screenshots/w1-inbox-trigger-imap.png)

**W2 · Incident to agent with approval**: start the run, poll it, ask for approval in chat, relay the decision, report the outcome.

![W2 canvas](screenshots/w2-incident-to-agent-with-approval.png)

**W2 · Incident sheet (Google)**: new rows start W2; W2's outcome updates the row.

![W2 sheet canvas](screenshots/w2-incident-sheet-google.png)

**W3 · Weekly digest**: per pack, a grounded answer, open alerts and new documents, merged into one digest.

![W3 canvas](screenshots/w3-weekly-digest.png)

**W4 · Chat agent using Sentinel over MCP**: n8n's AI Agent with a local Ollama model and Sentinel's MCP tools.

![W4 canvas](screenshots/w4-chat-agent-using-sentinel-over-mcp.png)

The GIF in [docs/media](../../docs/media/n8n-w2-approval.gif) shows W2 in test mode: the execution waits for a decision, the approval request arrives in the chat, Approve is clicked, and Sentinel records the decision from `n8n-approver`. It was recorded against the `make n8n-e2e` stack (Sentinel with the scripted model), with a local page standing in for the chat channel.

`make n8n-import` publishes the four workflows with a test mode. The IMAP and Google Sheets workflows stay inactive until their credentials are filled in.

HTTP nodes retry up to 3 times at a fixed interval (n8n's built-in retry has no exponential backoff) and have a timeout.

## Tokens and roles

`make n8n-up` creates two Sentinel API tokens for n8n, stores them in `.env` and adds their hashes to `SENTINEL_API_TOKENS`. If no token existed before, it also sets `SENTINEL_ANONYMOUS_ROLE=approver`, so local use without a token works as it did.

| n8n credential | Sentinel token | Role | Used by |
|---|---|---|---|
| Sentinel operator | `n8n-operator` | operator | W1 (job and alert reads), W2 (starting and reading agent runs), W3 (questions, alerts, documents), W4 (MCP) |
| Sentinel approver | `n8n-approver` | approver | W2 only: relays the decision a person made from the chat link |

W1 does not need a token to submit documents: its requests are signed with `SENTINEL_WEBHOOK_SECRET` instead.

## Credentials

[`credentials.json`](credentials.json) lists the credentials the workflows use, by name and fixed id. Values are `${VARIABLE}` or `${VARIABLE:-default}` placeholders filled from `.env` (or the environment) at import time and sent to the container through a pipe. A credential whose variables are not set is created empty if n8n does not have it yet, so workflows using it can be published, and left as it is otherwise, so a re-import never blanks values entered in the editor.

## Exporting

`make n8n-export` keeps each workflow's id, name, nodes, connections and settings, and drops instance state (timestamps, version ids, sharing, pinned test data, polling state). Every credential a workflow uses must have a stub in `credentials.json`; otherwise the export stops and names it. Files are named after the workflow.

`python -m integrations.n8n check` (run by CI and after every `make n8n-export`) fails on anything that looks like a secret, an email address or a URL outside the local hosts, on credentials that are not in `credentials.json`, on HTTP nodes calling Sentinel without `$env.SENTINEL_URL`, retries, a timeout or error handling, and on workflows without a test mode.

`make n8n-e2e` runs W1, W2 and W3 end to end in a throwaway n8n (its own compose project, removed afterwards) against Sentinel with a scripted model, with a local sink as the chat webhook: no model, key or account. CI runs it on every pull request.
