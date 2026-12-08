"""user.query_group_limit, таблица query_group (группы по запросам)

Revision ID: c4e1a7d93b25
Revises: b2d8f4a61c93
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c4e1a7d93b25"
down_revision = "b2d8f4a61c93"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user", sa.Column("query_group_limit", sa.Integer(), nullable=True))

    op.create_table(
        "query_group",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("marketplace", sa.String(64), nullable=False),
        sa.Column("geo", sa.String(128), nullable=False),
        sa.Column("level2", sa.String(256), nullable=False),
        sa.Column("level3", sa.String(256), nullable=False),
        sa.Column("level4", sa.String(256), nullable=False),
        sa.Column("search_query", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("submit_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("core_status", sa.String(32), nullable=True),
        sa.Column("core_error", sa.Text(), nullable=True),
        sa.Column("cycle_finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('pending', 'submitted', 'rejected', 'deleted')",
                           name="query_group_status_check"),
    )
    op.create_index("ix_query_group_owner", "query_group", ["owner_id"])
    op.create_index(
        "uq_query_group_active", "query_group",
        ["owner_id", "category", "marketplace", "geo", "level2", "level3", "level4"],
        unique=True, postgresql_where=sa.text("status IN ('pending', 'submitted')"))


def downgrade() -> None:
    op.drop_index("uq_query_group_active", table_name="query_group")
    op.drop_index("ix_query_group_owner", table_name="query_group")
    op.drop_table("query_group")
    op.drop_column("user", "query_group_limit")