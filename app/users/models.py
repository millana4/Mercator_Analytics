# ---------- Таблица пользователей ----------
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, Integer, String, func, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class User(Base):
    __tablename__ = "user"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    # unique=True + index=True — уникальный индекс, он и есть защита от дублей логина
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    # Внутренний клиент: больше бесплатных ниш (policies.FREE_NICHES_INTERNAL).
    # По умолчанию true на время тестирования; позже — false и админ-панель.
    is_internal: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), default=True)
    # Администратор админки задания (один человек): ставится вручную, через интерфейс не выдаётся.
    is_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)
    # Тариф: free | saas | corporate (список расширяется, см. app/access/tariffs.py).
    # Новый пользователь бесплатный; существующих миграция переводит в corporate.
    tariff: Mapped[str] = mapped_column(String(32), server_default=text("'free'"), default="free")
    # Лимит ниш (функция корпоративного тарифа). NULL - значение по умолчанию из policies;
    # меняет только администратор вручную.
    niche_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Лимит групп по запросам (функция корпоративного тарифа). NULL - значение по умолчанию
    # из policies; меняет только администратор вручную.
    query_group_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class UserSubscription(Base):
    __tablename__ = "user_subscription"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(64))
    marketplace: Mapped[str] = mapped_column(String(64))
    geo: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("user_id", "category", "marketplace", "geo",
                         name="uq_subscription_combo"),
    )
    
class FreeSubcategory(Base):
    """Подкатегории, открытые на бесплатном тарифе: администратор выбирает их для каждой
    категории (сколько - policies.FREE_SUBCATEGORIES_PER_CATEGORY). Название подкатегории
    такое же, как level_key уровня subcategory в расчётах."""
    __tablename__ = "free_subcategory"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    category: Mapped[str] = mapped_column(String(64))
    subcategory: Mapped[str] = mapped_column(String(256))

    __table_args__ = (
        UniqueConstraint("category", "subcategory", name="uq_free_subcategory"),
    )