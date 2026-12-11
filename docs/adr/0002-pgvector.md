# ADR 0002 — PostgreSQL + pgvector instead of a dedicated vector database

- Status: accepted
- Date: 2026-12-11

## Context

Sentinel stores relational data (documents, extracted fields, agent runs, alerts, webhook events) and chunk embeddings. Retrieval needs vector similarity, full-text search, and filters on extracted fields, all scoped to a pack. The project must cost nothing to run and deploy.

## Decision

Use a single PostgreSQL 16 database with the `pgvector` extension:

- Chunks hold a `vector(1024)` embedding (bge-m3) with an HNSW index (cosine), a generated `tsvector` column with a GIN index, and a `pack` column that partitions collections.
- Filters on extracted fields use the `documents.extracted` JSONB column (GIN-indexed) in the same SQL statement as the similarity search; `hnsw.iterative_scan` keeps filtered vector queries from returning too few rows.
- Free managed hosting exists (Neon free tier supports pgvector).

## Alternatives considered

- **Qdrant / Weaviate / Chroma**: strong vector features, but a second datastore to deploy, back up and keep consistent with the relational data; hybrid search and metadata joins would span two systems.
- **Elasticsearch / OpenSearch**: good BM25 and vectors, but heavy to run and no free managed tier suitable for a demo.

## Consequences

- One transactional store: re-indexing a document (delete old chunks, insert new ones, update extracted fields) is atomic.
- PostgreSQL full-text ranking lacks BM25 statistics; we compute IDF per query (ADR 0001).
- At very large scale (tens of millions of chunks) a dedicated engine may be needed; this is listed under limitations.
