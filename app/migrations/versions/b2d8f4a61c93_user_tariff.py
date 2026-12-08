"""user.tariff, user.niche_limit, free_subcategory

Revision ID: b2d8f4a61c93
Revises: a7c3e91b5d28
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b2d8f4a61c93"
down_revision = "a7c3e91b5d28"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Новые пользователи по умолчанию бесплатные (server_default), а все, кто уже есть,
    # становятся корпоративными: ничего не пропадает.
    op.add_column("user", sa.Column("tariff", sa.String(32), nullable=False,
                                    server_default="free"))
    op.add_column("user", sa.Column("niche_limit", sa.Integer(), nullable=True))
    op.execute(sa.text('UPDATE "user" SET tariff = \'corporate\''))

    op.create_table(
        "free_subcategory",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("subcategory", sa.String(256), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("category", "subcategory", name="uq_free_subcategory"),
    )


def downgrade() -> None:
    op.drop_table("free_subcategory")
    op.drop_column("user", "niche_limit")
    op.drop_column("user", "tariff")