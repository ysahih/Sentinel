# ADR 0007: Personal data: masking, search, erasure and retention

- Status: accepted
- Date: 2026-12-23

## Context

Documents such as accident reports name people. With a hosted model, passages leave the deployment. Under the GDPR a person can also ask where they appear and ask to be erased, and deleting a document was not enough: agent traces, LangGraph checkpoints, jobs and alerts kept copies of its text. Nothing expired either.

Citations constrain the solution. Every quote is verified against the source text, so whatever protects the data must not change the text the check compares.

## Decision

- **Masking wraps the provider.** `MaskedChat` and `MaskedEmbedding` implement the same protocols as the providers they wrap. Identifiers leave as placeholders and are restored in the reply, so chat, extraction, agent and MCP are all covered without knowing about it, and citations are verified on real text. The table that links the two lives in memory for one call. While streaming, only an unfinished `[…` is held back.
- **On by default for hosted providers only** (`SENTINEL_PRIVACY_MASKING=auto`). With a local model nothing leaves the deployment, and masking would only make a small model's task harder.
- **Detection by format and check digit.** Email, phone, IBAN, French social security number and payment card, each validated where the format allows. No model, no new dependency, and no false positive on the two packs' corpora.
- **Erasure is one transaction with a receipt.** It deletes the document, its alerts and jobs, and every run that read it, with its checkpoints. Runs go whole: cutting sentences out of a trace would leave a record that looks complete and is not. The receipt holds counts and the file's SHA-256, never its name.
- **The hash keeps an erased file out.** A watched folder or a webhook retry would otherwise bring it back.
- **Search takes a name or an identifier**, in the request body so it stays out of access logs, and matches a number in any spelling.
- **Retention is opt-in.** The worker deletes finished runs and jobs after a configured number of days. Runs awaiting approval are kept.

## Alternatives considered

- **Named-entity recognition** (spaCy, Presidio) would also catch names. It adds a model of several hundred megabytes to a container that must fit a free tier, and it misses some names while masking ordinary words, which breaks answers. It can be added later behind the same wrapper.
- **Masking at ingestion** protects the database too, but the original is lost, people would read placeholders, and an accident report without its people is not much of a report.
- **Soft deletion** is simpler to undo, which is the problem.

## Consequences

- Names, postal addresses and health details still reach a hosted provider. This is partial pseudonymisation, not anonymisation, and [rgpd.md](../rgpd.md) says so first.
- Masking has not been scored on the golden sets with Gemini. Their documents contain no identifier, so prompts are unchanged there and the published scores still apply; they say nothing about quality on masked text.
- Vectors computed by a hosted model before this change were made from unmasked text. Only passages with identifiers differ; re-ingest those documents.
- A run that mentions the document's file name is treated as having read it, so an erasure can remove slightly more than needed, never less.
- Only the current version's hash is recorded. An older version of the same file would be accepted.
- Search reads every passage of a pack. That is fine for thousands of documents and slow for millions.
- Database backups are out of reach.
