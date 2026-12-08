"""prod_specs_history: история признаков товаров-маячков по неделям

Revision ID: a7c3e91b5d28
Revises: f3b9d2c1a8e4
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a7c3e91b5d28"
down_revision = "f3b9d2c1a8e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # prod_specs_analysis хранит один, последний анализ на страту, и при том же составе
    # карточек не пересчитывается, поэтому прошлых значений там нет. Здесь - строка на страту
    # за каждый недельный запуск (день запуска + частоты признаков), из неё строится динамика.
    # Ссылки на сет и страту - UUID без внешнего ключа, база чужая.
    op.create_table(
        "prod_specs_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("stratum_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("marketplace", sa.String(64), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("geo", sa.String(128), nullable=False),
        sa.Column("stratum_label", sa.String(512), nullable=False),
        sa.Column("run_date", sa.Date(), nullable=False),
        sa.Column("analyzed_at", sa.DateTime(), nullable=False),
        sa.Column("n_cards", sa.Integer(), nullable=False),
        sa.Column("frequencies", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("stratum_id", "run_date", name="uq_prod_specs_history_stratum_date"),
    )
    op.create_index("ix_prod_specs_history_series", "prod_specs_history",
                    ["marketplace", "category", "geo", "run_date"])


def downgrade() -> None:
    op.drop_index("ix_prod_specs_history_series", table_name="prod_specs_history")
    op.drop_table("prod_specs_history")