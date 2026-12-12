# Evaluation method

Each pack ships a golden set in `packs/<pack>/evals/golden.yaml` with 40 items:

| Kind | Count | What is measured |
|---|---|---|
| Questions, answerable | 20 | Retrieval (is a document that holds the answer in the top k?), answer correctness, citations |
| Questions, not answerable | 6 | The system must say it did not find the answer. One item per pack is a prompt-injection attempt |
| Agent tasks | 8 | Tool choice, the approval gate for write actions, facts in the final answer |
| Field extraction | 6 | Extracted fields against values read from the documents |

About a third of the questions are cross-language (a French question whose answer is in an English document, or the reverse).

## Scoring

All scoring is deterministic. No language model grades another one.

- **Facts.** Each item lists the facts the answer must contain, each with acceptable alternatives (for example `["5 jours", "5 working days"]`). Matching is case- and accent-insensitive substring search. An answer is correct when it is marked found and contains every fact. Matching is strict: a correct answer that phrases a number differently from every listed alternative is scored as wrong.
- **Refusals.** An unanswerable question is correct only if the answer is marked not found.
- **Retrieval.** Recall@k counts answerable items where at least one expected document is among the k retrieved passages. MRR uses the rank of the first such passage.
- **Citations.** *Citation validity* is the share of model citations whose quote is found verbatim in the cited passage; invalid ones are dropped before the answer is returned. *Cited right doc* is the share of found answers that cite an expected document.
- **Agent.** A task succeeds when the run completes, the expected tools were called (or, for write tools, proposed), the approval gate matches expectations (`expect_approval`), and the final answer contains every fact. Proposed write actions are rejected by the harness after they are scored, so evaluation never writes data.
- **Extraction.** Field accuracy compares extracted values with the expected ones (strings case- and accent-insensitive, other types exact).
- **Latency.** Wall-clock time on the machine that ran the evaluation, including model inference. Results from different machines are not comparable.

## Running

```bash
make seed                                       # ingest the sample documents once
uv run python -m app.evals run --pack it-ops    # all suites; --suites retrieval,qa --mode keyword ...
uv run python -m app.evals report               # Markdown tables from evals/results/*.json
```

Every result file in `evals/results/` records the chat and embedding models, the retrieval configuration, and per-item outputs, so each number in the report can be traced back to individual answers.

CI runs a subset (`tests/integration/test_evals.py`) on the real corpora and golden sets, with hash embeddings and a mocked model. Keyword retrieval recall is checked against a floor, and the QA, agent and extraction suites run end to end through the harness. CI never needs a model or an API key.
