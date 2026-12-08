"""query_group.cycle_started_at: начало недельного раунда замера в ядре

Revision ID: e6a3c9d25f47
Revises: d5f2b8c14e36
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "e6a3c9d25f47"
down_revision = "d5f2b8c14e36"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("query_group", sa.Column("cycle_started_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("query_group", "cycle_started_at")