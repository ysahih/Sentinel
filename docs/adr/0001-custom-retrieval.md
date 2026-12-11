# ADR 0001 — Hand-written ingestion and retrieval instead of LangChain chains

- Status: accepted
- Date: 2026-12-11

## Context

Grounded answers are the product. Their quality depends on details that high-level chains (`RetrievalQA`, document loaders, text splitters) hide: how PDF headings and tables survive extraction, where chunks break, which text is embedded, how lexical and semantic results are merged, and whether a citation actually exists in the cited passage. We also need every step to be measurable by the evaluation suite and replaceable per configuration (vector-only vs hybrid, rerank on/off, provider A vs B).

## Decision

Ingestion and retrieval are written directly against the libraries they need:

- **Loading**: `pdfplumber` (font sizes for heading detection, table extraction, page numbers, running header/footer removal), `python-docx` (heading styles, body order of paragraphs and tables), a small Markdown parser.
- **Chunking**: headings first, then a token budget with ~12 % overlap; tables split with their header row repeated. Each chunk keeps page range and section path. The embedded text is prefixed with `title > section path`.
- **Search**: one SQL query per signal. Vector: pgvector cosine distance on an HNSW index. Lexical: PostgreSQL full-text search with unaccent + French/English stemming configurations, scored as Σ IDF(term) × (1 + ts_rank), because `ts_rank` alone has no corpus statistics and lets frequent words dominate. Title and section path are indexed with a higher weight than the body. Results are merged with Reciprocal Rank Fusion (k = 60); an optional cross-encoder reranks the fused pool.
- **Answering**: schema-constrained JSON (`answer`, `found`, `confidence`, `citations[{source, quote}]`). Sources are referenced by opaque ids (`S1`…) instead of document names, so the model cannot invent a document. Every quote is checked against the cited chunk (normalised for case, typographic quotes, dashes and whitespace; `...` elisions allowed, in order); failing quotes are dropped and reported, and an answer with no surviving citation is marked `grounded: false`.

LangGraph is still used for the agent (ADR 0003), where explicit state machines and human-in-the-loop interrupts are its strength.

## Consequences

- More code to own (≈ 1,000 lines for loaders, chunker, search and answering), covered by unit and integration tests.
- Each stage is observable (vector rank, keyword rank, fused score, rerank score per hit) and can be evaluated or swapped independently.
- No dependency on LangChain's fast-moving high-level APIs.
