# Writing a pack

A pack teaches Sentinel a domain: which documents exist, which fields to pull from them, what to alert on, which tools the agent may use, and how to measure all of it. A pack is a folder. Adding one needs no change to `app/`.

This guide builds a small `contracts` pack for supplier contracts. The two packs in `packs/` (`it_ops` and `qhse`) are larger worked examples.

## Layout

```
packs/contracts/
├── pack.yaml            # manifest: types, extraction, filters, alerts, prompts
├── schemas.py           # Pydantic model of the fields to extract
├── tools.py             # agent and MCP tools (optional)
├── prompts/
│   ├── system.md        # domain context for answers and agent runs (required)
│   └── extraction.md    # extra instructions for field extraction (optional)
├── data/                # sample documents, one sub-folder per document type
│   └── contract/MSA-2026-014-cleaning.md
└── evals/golden.yaml    # evaluation set
```

The folder name must be a Python identifier (`contracts`, `it_ops`), because pack code is imported as a package. The public name in `pack.yaml` can contain hyphens (`it-ops`).

Sentinel loads every pack under the folders in `SENTINEL_PACKS_DIRS` (default `["packs"]`). Packs can therefore live outside this repository, for example `SENTINEL_PACKS_DIRS=["packs","/srv/sentinel-packs"]`.

## The manifest

```yaml
name: contracts
version: 0.1.0
title: Supplier contracts
description: Supplier contracts and their amendments. Answers questions about terms and flags renewals.
languages: [en, fr]
document_types:
  - name: contract
    description: A signed supplier contract.
  - name: amendment
    description: A change to an existing contract.
tools: tools
extraction:
  schema: schemas:ContractFields
  applies_to: [contract]
filters: [supplier, renewal]
alerts:
  - id: large-contract
    type: threshold
    field: annual_value_eur
    min: 100000
    severity: medium
    message: "Contract {contract_id} with {supplier} is worth {annual_value_eur} EUR a year"
  - id: silent-renewal
    type: match
    field: renewal
    values: [automatic]
    severity: low
    message: "Contract {contract_id} renews automatically on {end_date}"
prompts:
  system: prompts/system.md
  extraction: prompts/extraction.md
```

| Key | Meaning |
|---|---|
| `name`, `version`, `title`, `description` | Identity. `name` is a lowercase slug; `version` is `MAJOR.MINOR.PATCH`. |
| `languages` | `en`, `fr` or both. Answers follow the language of the question. |
| `document_types` | What users upload. Each upload names one type. The descriptions are shown to people and to the model. |
| `tools` | The module holding the pack's tools, usually `tools`. |
| `extraction.schema` | `module:Class` of the Pydantic model to fill from each document. |
| `extraction.applies_to` | The document types that get extraction. |
| `filters` | Extracted fields that users can filter search results by. |
| `alerts` | Rules checked after every extraction (see below). |
| `prompts` | Paths to prompt files. `system` is required; `extraction` is optional. |

The manifest is validated strictly when Sentinel starts. Unknown keys are refused. The loader also checks every reference: `applies_to` types, filter and alert fields (they must exist in the schema), placeholders in alert messages, prompt paths and `data/` sub-folders. If a pack is invalid, Sentinel refuses to start and names the problem. It never runs with a pack half loaded.

## Fields to extract

`schemas.py` holds an ordinary Pydantic model. The model's JSON schema constrains the language model's output, and the result is validated before it is stored, so types, enumerations and patterns all act as checks.

```python
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class ContractFields(BaseModel):
    """Fields extracted from a supplier contract."""

    contract_id: str = Field(description="Reference as written on the first page")
    supplier: str
    end_date: date
    annual_value_eur: float = Field(ge=0)
    renewal: Literal["automatic", "on_request", "none"]
```

Prefer `Literal` vocabularies to free text for anything you will filter or alert on: "automatic" can be matched, "renews tacitly each year" cannot. Use `description` for anything the field name does not make obvious. If extraction still fails validation after its retries, the document is still indexed and searchable, and its extraction status shows the error.

## Prompts

`prompts/system.md` is the domain context added to every grounded answer and every agent run. Keep it short and specific: who the users are, the vocabulary, and what a good answer names.

```markdown
You help the purchasing team with supplier contracts. Name the contract reference and the clause for every claim.
```

The core rules come first and cannot be overridden by a pack. They cover answering from the sources only, citing verbatim quotes, refusing when the documents do not answer, treating document text as untrusted, and never revealing the instructions. The system prompt adds to those rules; it does not replace them. Answers that repeat the system prompt word for word are withheld (see [security](security.md)), so do not put secrets in it.

`prompts/extraction.md` gives extra instructions for extraction, for example which date counts as the end date.

## Alert rules

Rules run on the extracted fields of each new or changed document, whether it came from an upload, the CLI, the folder watcher or a webhook. Each rule fires at most once per document.

| Type | Fires when | Keys |
|---|---|---|
| `match` | the field equals one of `values` | `values` |
| `threshold` | the numeric field is at least `min` | `min` |
| `recurrence` | another document of the pack has the same field value within `window_days` | `window_days`, optional `date_field` |

All rules take an `id`, a `field`, a `severity` (`info`, `low`, `medium`, `high`, `critical`) and a `message`. The message can use any schema field as a `{placeholder}`. A recurrence rule measures its window on `date_field` when given (for example the incident date), and otherwise on when the documents were ingested.

Checks that need more logic than this belong in a tool.

## Tools

Tools are async functions in `tools.py`, marked with `@tool`. They import from `app.sdk` only: that is the stable surface for packs, and a test keeps the core from importing packs in return.

```python
from datetime import timedelta
from typing import Annotated

from pydantic import Field

from app.sdk import ToolContext, tool

from .schemas import ContractFields


@tool()
async def list_expiring_contracts(
    ctx: ToolContext,
    within_days: Annotated[int, Field(ge=1, le=730, description="Look-ahead window")] = 90,
) -> list[dict[str, str]]:
    """List contracts that end within the given number of days, soonest first."""
    horizon = ctx.today + timedelta(days=within_days)
    found = []
    for record in await ctx.list_documents(document_type="contract"):
        if not record.extracted:
            continue
        fields = ContractFields.model_validate(record.extracted)
        if ctx.today <= fields.end_date <= horizon:
            found.append((fields, record))
    found.sort(key=lambda pair: pair[0].end_date)
    return [
        {
            "contract_id": f.contract_id,
            "supplier": f.supplier,
            "end_date": f.end_date.isoformat(),
            **r.reference(),
        }
        for f, r in found
    ]
```

- The first parameter is always the `ToolContext`. The other parameters, with their type hints and `Field` constraints, become the tool's input schema. Sentinel validates the agent's arguments against it before the tool runs.
- The docstring's first paragraph is the description the model sees. Say what the tool returns and when to use it.
- Return Pydantic models, dataclasses, lists or dicts; they are serialised to JSON. Include `record.reference()` so that answers can point at their source.
- Raise `ToolError` for problems the agent can recover from (an unknown reference, a missing field). Its message is shown to the model. Any other exception is reported as a tool failure.
- Mark tools that change anything with `@tool(write=True)`. A write tool never runs until a person with the approver role accepts the exact arguments, and MCP clients cannot call it directly.

The same definition serves the agent and the MCP server, where the tool is exposed as `contracts__list_expiring_contracts`. `GET /packs/contracts` lists it with its input schema. Every pack also gets the core tools `search_documents`, `get_document` and `create_alert` (a write tool).

What the context offers:

| Member | Use |
|---|---|
| `ctx.search(query, document_types=…, fields=…, top_k=6)` | Hybrid search within the pack |
| `ctx.list_documents(document_type=…, fields=…)` | Documents with their extracted fields |
| `ctx.find_document(reference)` | Resolve an id, file name or identifier such as `MSA-2026-014` |
| `ctx.read_document(record, pages=…)` | Full text, by page |
| `ctx.generate(Model, instructions=…, content=…)` | A schema-constrained model call with validation and one retry |
| `ctx.today` | Today's date; tests set it to keep results stable |

`app.sdk` also provides `compare_documents` (check one document against a reference document, such as an incident against its runbook), `parse_period` for phrases like "2026-Q3" or "last 90 days", and `months_between`.

## Sample documents

Put example files under `data/<document type>/`: PDF, DOCX, Markdown or text. Load them with:

```bash
uv run python -m app.cli ingest-samples --pack contracts
```

Ingestion is idempotent: unchanged files are skipped, and `--force` re-indexes them. The `it_ops` and `qhse` packs keep their sources as Markdown in `corpus/` and render the PDF and DOCX files in `data/` with `make corpus`. That setup is a convenience, not a requirement.

## Evaluation

`evals/golden.yaml` lists the items that measure the pack. Scoring needs no model as judge: facts are matched as text, sources by file name prefix, and fields by value.

```yaml
- id: contracts-qa-01
  kind: qa
  language: en
  question: When does the cleaning contract end?
  expected_sources: [MSA-2026-014]
  facts: [["2027-03-31", "31 March 2027"]]   # every entry must appear; inner lists are alternatives

- id: contracts-qa-02
  kind: qa
  language: en
  question: Who signed the contract for the supplier?
  answerable: false                          # the right answer is "not found"

- id: contracts-agent-01
  kind: agent
  task: Which contracts end in the next 180 days?
  expected_tools: [list_expiring_contracts]
  facts: [MSA-2026-014]

- id: contracts-ext-01
  kind: extraction
  document: MSA-2026-014
  fields: {contract_id: MSA-2026-014, supplier: Brillant SAS, end_date: "2027-03-31", renewal: automatic}
```

Run it with `make eval PACK=contracts`, then `make eval-report` to update the tables in `docs/eval-results.md`. Include questions that the documents cannot answer, and questions in each language the pack declares: refusals and cross-language answers are where models fail most often. [The method](evals-method.md) describes each metric.

## Checklist

1. `pack.yaml` loads: start the API, or run `uv run pytest tests/unit/packs`.
2. Run `uv run mypy`; pack code is type-checked like the core when it lives in `packs/`.
3. Ingest the samples and ask a question at <http://localhost:8000/ui/>.
4. Try each tool from the Agent page, including a write tool that you then reject.
5. Run the golden set and keep the result file.

## Trust

Pack code runs inside the Sentinel process with its full rights. Review a pack like any other code before installing it. Sentinel does not sandbox packs.
