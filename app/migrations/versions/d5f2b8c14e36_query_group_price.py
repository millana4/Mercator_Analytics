"""query_group_price: история пересчётов цен групп по запросам

Revision ID: d5f2b8c14e36
Revises: c4e1a7d93b25
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d5f2b8c14e36"
down_revision = "c4e1a7d93b25"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "query_group_price",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("computed_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("cycle_finished_at", sa.DateTime(), nullable=False),
        sa.Column("n_cards", sa.Integer(), nullable=False),
        sa.Column("price_p25", sa.Float(), nullable=True),
        sa.Column("price_median", sa.Float(), nullable=True),
        sa.Column("price_p75", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["group_id"], ["query_group.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "cycle_finished_at", name="uq_query_group_price_cycle"),
    )
    op.create_index("ix_query_group_price_group", "query_group_price",
                    ["group_id", "computed_at"])


def downgrade() -> None:
    op.drop_index("ix_query_group_price_group", table_name="query_group_price")
    op.drop_table("query_group_price")