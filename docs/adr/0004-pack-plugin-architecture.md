# ADR 0004 — Pack plug-in architecture

- Status: accepted
- Date: 2026-12-11

## Context

Sentinel must serve several domains (IT operations, QHSE compliance, and others later) from one codebase. Domain knowledge — document types, structured fields, tools, prompts, alert rules, evaluation sets — changes per customer, while ingestion, retrieval, the agent loop and the API do not. Adding a domain must not require editing the core.

## Decision

A **pack** is a self-contained folder discovered at startup from the directories listed in `SENTINEL_PACKS_DIRS` (default `packs/`):

- `pack.yaml` is validated by a strict Pydantic model (`app/packs/manifest.py`): unknown keys are rejected, cross-references (extraction `applies_to`, filters, alert fields, alert message placeholders, prompt paths, `data/` sub-folders) are checked at load time, and the application refuses to start on an invalid pack.
- Python code (`schemas.py`, `tools.py`) is imported **by path**: each pack folder is registered as a synthetic package (`sentinel_packs.<name>_<hash>`), so relative imports work inside a pack, nothing is added to `sys.path`, and two copies of a pack in different folders never collide.
- Tools are plain async functions marked with `@tool` from `app.sdk`. The decorator only attaches metadata; the loader collects decorated functions from the pack's tools module. Input schemas are derived from type hints, so the same definition serves the agent, the API and the MCP server. Tools declare `write=True` to require human approval.
- Alert rules are declarative (`match`, `threshold`, `recurrence`) rather than arbitrary code, so they can be validated against the extraction schema and displayed in the UI.
- Packs depend on `app.sdk`; the core never imports packs. A test parses every module under `app/` and fails on any import of `packs` or `sentinel_packs`, and a second test rejects domain vocabulary in core code.

Pack folders use Python-identifier names (`packs/it_ops`) while the public pack name keeps its slug (`it-ops`). This lets `mypy --strict` type-check pack code as ordinary packages.

## Consequences

- A new domain is a folder copy away; `tests/unit/packs/test_packs_api.py` loads the dummy pack from an arbitrary directory and calls its tools with no core change.
- Pack code runs in-process with full privileges: packs are trusted code, reviewed like the core. Untrusted third-party packs would need sandboxing (out of scope).
- Declarative alert rules cover thresholds, enumerations and recurrence; richer checks go into pack tools.
