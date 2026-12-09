"""analysis_run: фиксированная выборка запуска (card_ids, sample_after)

Revision ID: c4e8a1d7f3b6
Revises: f7b4d0e36a58
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c4e8a1d7f3b6"
down_revision = "f7b4d0e36a58"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysis_run", sa.Column(
        "card_ids", postgresql.ARRAY(postgresql.UUID(as_uuid=True)), nullable=True))
    op.add_column("analysis_run", sa.Column("sample_after", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("analysis_run", "sample_after")
    op.drop_column("analysis_run", "card_ids")
