"""search_point_stratum: страты (запросы), вышедшие за свой коридор в точках выдачи

Revision ID: f7b4d0e36a58
Revises: e6a3c9d25f47
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f7b4d0e36a58"
down_revision = "e6a3c9d25f47"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "search_point_stratum",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("point_id", sa.BigInteger(), nullable=False),
        sa.Column("stratum_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("query", sa.String(512), nullable=True),
        sa.Column("item", sa.String(256), nullable=True),
        sa.Column("subcategory", sa.String(256), nullable=True),
        sa.Column("prev_n", sa.Integer(), nullable=False),
        sa.Column("kept_n", sa.Integer(), nullable=False),
        sa.Column("repeat_pct", sa.Float(), nullable=False),
        sa.Column("normal_pct", sa.Float(), nullable=False),
        sa.Column("band_low", sa.Float(), nullable=False),
        sa.Column("band_high", sa.Float(), nullable=False),
        sa.Column("z", sa.Float(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.ForeignKeyConstraint(["point_id"], ["search_point.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("point_id", "stratum_id", name="uq_search_point_stratum"),
    )


def downgrade() -> None:
    op.drop_table("search_point_stratum")