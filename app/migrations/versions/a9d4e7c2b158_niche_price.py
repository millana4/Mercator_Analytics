"""niche_price: цены ниши на маркетплейсе за сутки (P25, медиана, P75)

Revision ID: a9d4e7c2b158
Revises: c4e8a1d7f3b6
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a9d4e7c2b158"
down_revision = "c4e8a1d7f3b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "niche_price",
        sa.Column("niche_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("computed_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("n_cards", sa.Integer(), nullable=False),
        sa.Column("price_p25", sa.Float(), nullable=True),
        sa.Column("price_median", sa.Float(), nullable=True),
        sa.Column("price_p75", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["niche_id"], ["niche.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("niche_id", "price_date"),
    )


def downgrade() -> None:
    op.drop_table("niche_price")
