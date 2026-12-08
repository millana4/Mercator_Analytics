# ---------- Группы по запросам: задания пользователей ----------
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class GroupStatus:
    """Статус группы на стороне аналитики. Обработка в ядре - отдельно, core_status."""
    PENDING = "pending"        # сохранена, в ядро ещё не отправлена - досылается
    SUBMITTED = "submitted"    # ядро приняло
    REJECTED = "rejected"      # ядро отклонило (400): причина в submit_error, лимит не занимает
    DELETED = "deleted"        # удалена


# Группы, которые занимают лимит и не допускают повтора той же строки
ACTIVE_STATUSES = (GroupStatus.PENDING, GroupStatus.SUBMITTED)


class QueryGroup(Base):
    """Группа по запросам: одна строка таблицы пользователя (уровни 2-4).
    id уходит в ядро как external_id. Видна только владельцу."""
    __tablename__ = "query_group"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(64))
    marketplace: Mapped[str] = mapped_column(String(64))
    geo: Mapped[str] = mapped_column(String(128))
    level2: Mapped[str] = mapped_column(String(256))
    level3: Mapped[str] = mapped_column(String(256))
    level4: Mapped[str] = mapped_column(String(256))
    search_query: Mapped[str] = mapped_column(Text)      # уровень 4 + уровень 3, без повторов слов
    status: Mapped[str] = mapped_column(String(16), server_default=GroupStatus.PENDING,
                                        default=GroupStatus.PENDING)
    submit_error: Mapped[str | None] = mapped_column(Text)   # почему не отправлена / не отправлено удаление
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Состояние обработки в ядре. Копируется планировщиком (раз в минуту) у принятых ядром групп.
    core_status: Mapped[str | None] = mapped_column(String(32))
    core_error: Mapped[str | None] = mapped_column(Text)
    # Когда ядро закончило набор карточек группы (подбор / донабор): отметка для пересчёта цен
    cycle_finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Начало последнего недельного раунда замера: замеры раньше него для цен группы устарели
    cycle_started_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'submitted', 'rejected', 'deleted')",
                        name="query_group_status_check"),
        # одна и та же строка таблицы у владельца в связке - один раз (среди живых групп)
        Index("uq_query_group_active", "owner_id", "category", "marketplace", "geo",
              "level2", "level3", "level4", unique=True,
              postgresql_where=text("status IN ('pending', 'submitted')")),
        Index("ix_query_group_owner", "owner_id"),
    )



class QueryGroupPrice(Base):
    """Результат одного пересчёта цен группы. Пересчёт идёт, когда в ядре отметка
    «набор закончен» (cycle_finished_at) новее, чем в последнем пересчёте. Строки не
    перезаписываются: история - основа графика трёх линий. Цены пусты, если карточек
    с ценой оказалось меньше QUERY_GROUP_MIN_PRICED."""
    __tablename__ = "query_group_price"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    group_id: Mapped[UUID] = mapped_column(ForeignKey("query_group.id", ondelete="CASCADE"))
    computed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    cycle_finished_at: Mapped[datetime] = mapped_column(DateTime)   # отметка ядра, за которую расчёт
    n_cards: Mapped[int] = mapped_column(Integer)                   # карточек с ценой в расчёте
    price_p25: Mapped[float | None] = mapped_column(Float)          # «Низкая»
    price_median: Mapped[float | None] = mapped_column(Float)       # «Средняя»
    price_p75: Mapped[float | None] = mapped_column(Float)          # «Средне-высокая»

    __table_args__ = (
        UniqueConstraint("group_id", "cycle_finished_at", name="uq_query_group_price_cycle"),
        Index("ix_query_group_price_group", "group_id", "computed_at"),
    )