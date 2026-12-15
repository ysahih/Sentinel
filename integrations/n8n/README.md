# n8n workflows for Sentinel

Self-hosted n8n (Community Edition, pinned to 3.6.4) runs next to Sentinel under the Compose profile `automation`. Plain `docker compose up` does not start it.

```bash
make n8n-up       # fills in missing .env values, starts db, api, worker and n8n
make n8n-import   # imports the credential stubs and every workflow in workflows/
make n8n-export   # writes the workflows edited in n8n back to workflows/, sanitised
make n8n-down
```

The editor is at http://localhost:5678, bound to localhost only.

## Tokens and roles

`make n8n-up` creates two Sentinel API tokens for n8n, stores them in `.env` and adds their hashes to `SENTINEL_API_TOKENS`. If no token existed before, it also sets `SENTINEL_ANONYMOUS_ROLE=approver`, so local use without a token works as it did.

| n8n credential | Sentinel token | Role | Used by |
|---|---|---|---|
| Sentinel operator | `n8n-operator` | operator | W1 (job and alert reads), W2 (starting agent runs), W3 (questions) |
| Sentinel approver | `n8n-approver` | approver | W2 only: relays the decision a person made in chat |

W1 does not need a token to submit documents: its requests are signed with `SENTINEL_WEBHOOK_SECRET` instead. W4 talks to Sentinel's MCP endpoint with the operator token.

## Credentials

[`credentials.json`](credentials.json) lists the credentials the workflows use, by name and fixed id. Values are `${VARIABLE}` placeholders filled from `.env` (or the environment) at import time and sent to the container through a pipe. A credential whose variables are not set is skipped, so a re-import never blanks one completed in the editor.

## Exporting

`make n8n-export` keeps each workflow's id, name, nodes, connections and settings, and drops instance state (timestamps, version ids, sharing, pinned test data, polling state). Every credential a workflow uses must have a stub in `credentials.json`; otherwise the export stops and names it.
