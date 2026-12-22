# ADR 0006: Automations with self-hosted n8n

- Status: accepted
- Date: 2026-12-19

## Context

Teams want Sentinel to act on what already happens around them: postmortems and incident reports arrive by email, incidents are tracked in a spreadsheet, discussions happen in Discord or Slack, and managers read a weekly email. Each of these is an integration with an outside service, its credentials and its failure modes. Writing them into Sentinel would put domain- and vendor-specific code into a core that is meant to stay domain-agnostic. It would also make every new connector a code change.

The project must cost nothing to run, keep secrets out of the repository, and stay testable without any external account.

## Decision

Integrations live outside the core, as n8n workflows that call Sentinel's public API:

- **n8n Community Edition, self-hosted.** It runs as a Compose service under the profile `automation`, pinned to one version (3.6.4), with its data in a named volume and its port bound to localhost. n8n Cloud is not used.
- **Sentinel stays as it was.** The workflows use the existing endpoints: the signed document webhook, jobs, alerts, documents, chat, agent runs and approvals, and the MCP endpoint. The only addition to the core is a `document_id` filter on the alerts list, so W1 can report the alerts of the document it sent.
- **Least privilege.** n8n holds two API tokens: an operator token for everything it does on its own, and an approver token used only to relay a decision a person made from a chat link. Document submission uses the HMAC-signed webhook rather than a token.
- **Approvals stay human.** W2 never decides by itself: a person opens an Approve or Reject link, which resumes n8n's wait node with a per-execution signature. Silence rejects the action after a time limit.
- **Workflows as files.** The JSON files in `integrations/n8n/workflows` are the source of truth. `make n8n-import` loads them with n8n's CLI; `make n8n-export` writes edits back without instance state. Credentials are referenced by name and fixed id; their values are `${VARIABLE}` placeholders filled from `.env` at import time.
- **A test mode in every workflow.** A token-protected webhook runs the same nodes as the live trigger, with no external account. The IMAP and Google Sheets triggers are separate workflows that call the main ones, so the main workflows can be published, and tested, without those credentials.
- **Checked in CI.** A static check fails on anything that looks like a secret, an email address or an unknown host, and enforces the workflow rules (Sentinel base URL, retries, timeouts, error handling, a test mode). An end-to-end job runs W1, W2 and W3 in the pinned n8n against Sentinel with a scripted model.

## Alternatives considered

- **Connectors in Sentinel** (an IMAP poller, a Sheets client, chat notifiers): full control and one deployment, but vendor code in a domain-agnostic core, credentials for third parties inside the API process, and a release for every new connector.
- **Zapier or Make**: hosted, with more connectors, but the free tiers are small and the data leaves the machine. They cannot be tested in CI without an account.
- **Node-RED or Huginn**: free and self-hosted too, with weaker connectors for Google Sheets and no built-in AI agent with an MCP client.
- **Temporal or Airflow**: strong for durable pipelines written as code. Heavy for event-driven glue that operators should be able to change in an editor.

## Consequences

- New integrations need no change to Sentinel; non-developers can adjust routing rules, questions and channels in the editor.
- Sentinel's API becomes a contract that the workflows depend on; the end-to-end job catches breaking changes.
- One more service to run and upgrade. The image is pinned, and upgrades go through the end-to-end job.
- Sentinel records approvals relayed by n8n as `n8n-approver`, not as the person who clicked. Decisions that need a named reviewer should be made in Sentinel's interface.
- n8n's retries use a fixed interval (3 attempts, 3 s apart), not exponential backoff.
- The Code nodes need access to n8n's environment (`N8N_BLOCK_ENV_ACCESS_IN_NODE=false`), so whoever can edit workflows can read the webhook secret.
