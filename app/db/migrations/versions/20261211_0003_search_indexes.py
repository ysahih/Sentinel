"""full-text search configs, tsvector column and vector index

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONFIGS = {"sentinel_fr": "french_stem", "sentinel_en": "english_stem"}
_CONFIG = (
    "CASE WHEN language = 'fr' THEN 'sentinel_fr'::regconfig ELSE 'sentinel_en'::regconfig END"
)
TSV_EXPRESSION = (
    f"setweight(to_tsvector({_CONFIG}, context), 'A') || "
    f"setweight(to_tsvector({_CONFIG}, text), 'D')"
)


def upgrade() -> None:
    for name, stemmer in CONFIGS.items():
        base = "french" if name.endswith("fr") else "english"
        op.execute(f"CREATE TEXT SEARCH CONFIGURATION {name} (COPY = {base})")
        op.execute(
            f"ALTER TEXT SEARCH CONFIGURATION {name} "
            f"ALTER MAPPING FOR hword, hword_part, word WITH unaccent, {stemmer}"
        )
    op.execute("ALTER TABLE chunks ADD COLUMN context text NOT NULL DEFAULT ''")
    op.execute(
        f"ALTER TABLE chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS ({TSV_EXPRESSION}) STORED"
    )
    op.execute("CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")
    op.execute(
        "CREATE INDEX ix_chunks_embedding_hnsw ON chunks "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    op.execute("CREATE INDEX ix_documents_extracted ON documents USING gin (extracted)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_documents_extracted")
    op.execute("DROP INDEX IF EXISTS ix_chunks_embedding_hnsw")
    op.execute("DROP INDEX IF EXISTS ix_chunks_tsv")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS tsv")
    op.execute("ALTER TABLE chunks DROP COLUMN IF EXISTS context")
    for name in CONFIGS:
        op.execute(f"DROP TEXT SEARCH CONFIGURATION IF EXISTS {name}")
