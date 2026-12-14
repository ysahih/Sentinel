"""record which embedding model indexed each document

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing rows stay NULL ("unknown") and are re-embedded the next time they are ingested.
    op.add_column("documents", sa.Column("embedding_model", sa.String(128)))


def downgrade() -> None:
    op.drop_column("documents", "embedding_model")
