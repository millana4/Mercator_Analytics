# ---------- Таблицы результатов аналитики (своя база analytics) ----------
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index,
                        Integer, String, Text, UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.db.base import Base
import app.users.models  # noqa: F401
import app.niches.models  # noqa: F401
import app.query_groups.models  # noqa: F401


class AnalysisRun(Base):
    """Один расчёт одного среза: сет + уровень + алгоритм.
    Ссылки на сет и страты хранятся как UUID без внешнего ключа - база чужая."""
    __tablename__ = "analysis_run"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)

    # откуда взяты данные
    source_set_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    marketplace: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(64))
    geo: Mapped[str] = mapped_column(String(128))

    # что считали
    level: Mapped[str] = mapped_column(String(16))        # category | subcategory | item
    level_key: Mapped[str] = mapped_column(String(256))   # название среза
    algorithm: Mapped[str] = mapped_column(String(16))    # EWMA | MACD

    # на какой выборке
    computed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    grid_point_at: Mapped[datetime] = mapped_column(DateTime)   # точка сетки, за которую расчёт
    data_from: Mapped[datetime | None] = mapped_column(DateTime)
    data_to: Mapped[datetime | None] = mapped_column(DateTime)
    n_cards: Mapped[int] = mapped_column(Integer)
    total_quota: Mapped[int] = mapped_column(Integer)
    deficit_share: Mapped[float] = mapped_column(Float, default=0.0)
    scale_factor: Mapped[float] = mapped_column(Float, default=1.0)

    # результат
    sufficient: Mapped[bool] = mapped_column(Boolean, default=True)
    insufficient_reason: Mapped[str | None] = mapped_column(Text)
    warning: Mapped[str | None] = mapped_column(Text)
    params_json: Mapped[str | None] = mapped_column(Text)   # параметры алгоритма на момент расчёта

    # Выборка этого запуска: карточки, отобранные в точке расчёта. Фиксируется и больше не
    # меняется; действует на точки сетки (sample_after; grid_point_at], sample_after = NULL -
    # с начала ряда. У запусков до введения фиксации выборки нет (NULL).
    card_ids: Mapped[list[UUID] | None] = deferred(mapped_column(ARRAY(PGUUID(as_uuid=True))))
    sample_after: Mapped[datetime | None] = mapped_column(DateTime)

    events: Mapped[list["AnalysisEvent"]] = relationship(
        back_populates="run", cascade="all, delete-orphan")
    curve_points: Mapped[list["MarketCurvePoint"]] = relationship(
        back_populates="run", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("source_set_id", "level", "level_key", "algorithm", "grid_point_at",
                         name="uq_run_snapshot_point"),
    )


class AnalysisEvent(Base):
    """Одно обнаруженное событие. Величина и скорость хранятся в ЛОГ-единицах:
    перевод в проценты - на выводе, чтобы не терять точность при агрегации."""
    __tablename__ = "analysis_event"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_run.id", ondelete="CASCADE"))

    direction: Mapped[str] = mapped_column(String(8))     # down | up
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    peak_at: Mapped[datetime] = mapped_column(DateTime)
    duration_days: Mapped[float] = mapped_column(Float)
    is_open: Mapped[bool] = mapped_column(Boolean, default=False)   # событие не завершено

    participation_pct: Mapped[float] = mapped_column(Float)
    participation_ci_low: Mapped[float | None] = mapped_column(Float)
    participation_ci_high: Mapped[float | None] = mapped_column(Float)

    participants: Mapped[list["AnalysisEventParticipant"]] = relationship(
        back_populates="event", cascade="all, delete-orphan")

    magnitude_mean_log: Mapped[float | None] = mapped_column(Float)
    magnitude_peak_log: Mapped[float | None] = mapped_column(Float)
    magnitude_ci_low_log: Mapped[float | None] = mapped_column(Float)
    magnitude_ci_high_log: Mapped[float | None] = mapped_column(Float)

    speed_mean_log: Mapped[float | None] = mapped_column(Float)
    speed_peak_log: Mapped[float | None] = mapped_column(Float)
    speed_ci_low_log: Mapped[float | None] = mapped_column(Float)
    speed_ci_high_log: Mapped[float | None] = mapped_column(Float)

    run: Mapped[AnalysisRun] = relationship(back_populates="events")


class MarketCurvePoint(Base):
    """Средний сглаженный уровень рынка в точке сетки - основа графика."""
    __tablename__ = "market_curve_point"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_run.id", ondelete="CASCADE"))
    parsed_at: Mapped[datetime] = mapped_column(DateTime)
    level_value: Mapped[float | None] = mapped_column(Float)   # log-уровень

    run: Mapped[AnalysisRun] = relationship(back_populates="curve_points")


class AnalysisEventParticipant(Base):
    """Карточка, участвовавшая в конкретном событии - для кнопки
    "Посмотреть участников" на фронте."""
    __tablename__ = "analysis_event_participant"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_event.id", ondelete="CASCADE"))
    card_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    sku: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(512))
    url: Mapped[str] = mapped_column(String(1024))

    event: Mapped["AnalysisEvent"] = relationship(back_populates="participants")

    __table_args__ = (
        UniqueConstraint("event_id", "card_id", name="uq_event_participant"),
    )




class SearchPoint(Base):
    """Суточный снимок поисковой выдачи сета: повторяемость к снимку на сутки раньше,
    индикатор и погода. Ряд сета пересчитывается в каждом батче целиком."""
    __tablename__ = "search_point"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_set_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    marketplace: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(64))
    geo: Mapped[str] = mapped_column(String(128))

    run_at: Mapped[datetime] = mapped_column(DateTime)       # суточный снимок
    prev_run: Mapped[datetime] = mapped_column(DateTime)     # снимок на сутки раньше
    strata_n: Mapped[int] = mapped_column(Integer)           # общих страт в сравнении
    strata_total: Mapped[int] = mapped_column(Integer)       # страт в сете
    repeat_pct: Mapped[float | None] = mapped_column(Float)

    # индикатор: обычная повторяемость, коридор, z, статус
    # (few_strata | warmup | normal | low | high)
    normal_pct: Mapped[float | None] = mapped_column(Float)
    band_low: Mapped[float | None] = mapped_column(Float)
    band_high: Mapped[float | None] = mapped_column(Float)
    z: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16))

    # погода за сутки до снимка
    temp_mean: Mapped[float | None] = mapped_column(Float)
    temp_now: Mapped[float | None] = mapped_column(Float)
    temp_min: Mapped[float | None] = mapped_column(Float)
    temp_max: Mapped[float | None] = mapped_column(Float)
    precip: Mapped[float | None] = mapped_column(Float)

    computed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("source_set_id", "run_at", name="uq_search_point_run"),
    )

class SearchPointStratum(Base):
    """Страта (поисковый запрос), у которой повторяемость в день точки выдачи вышла за её
    собственный коридор (status: low - ниже, high - выше). Пишется вместе с точкой при
    пересчёте ряда, у любой точки; если страты из коридора не выходили, строк нет. Название
    страты копируется из сета, чтобы оно осталось после его вывода."""
    __tablename__ = "search_point_stratum"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    point_id: Mapped[int] = mapped_column(ForeignKey("search_point.id", ondelete="CASCADE"))
    stratum_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    query: Mapped[str | None] = mapped_column(String(512))          # поисковый запрос страты
    item: Mapped[str | None] = mapped_column(String(256))
    subcategory: Mapped[str | None] = mapped_column(String(256))
    prev_n: Mapped[int] = mapped_column(Integer)                    # карточек в выдаче накануне
    kept_n: Mapped[int] = mapped_column(Integer)                    # из них осталось
    repeat_pct: Mapped[float] = mapped_column(Float)                # повторяемость страты за день, %
    normal_pct: Mapped[float] = mapped_column(Float)                # её обычная повторяемость, %
    band_low: Mapped[float] = mapped_column(Float)                  # коридор страты
    band_high: Mapped[float] = mapped_column(Float)
    z: Mapped[float] = mapped_column(Float)                         # отклонение в разбросах
    status: Mapped[str] = mapped_column(String(8))                  # low - ниже коридора, high - выше

    __table_args__ = (
        UniqueConstraint("point_id", "stratum_id", name="uq_search_point_stratum"),
    )

    
class WeatherHourly(Base):
    """Почасовая погода по гео (Open-Meteo), местное время. Кеш для погоды снимков."""
    __tablename__ = "weather_hourly"

    geo: Mapped[str] = mapped_column(String(128), primary_key=True)
    time: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    temp: Mapped[float | None] = mapped_column(Float)        # °C
    precip: Mapped[float | None] = mapped_column(Float)      # мм за час
    cloud: Mapped[float | None] = mapped_column(Float)       # облачность, %
    code: Mapped[int | None] = mapped_column(Integer)  # код погоды WMO


class ProdSpecsAnalysis(Base):
    """Анализ страты для закупок (шаг 2): отобранные карточки и группы трендовых предметов.
    Одна запись на страту. Отпечаток состава не изменился - анализ не пересчитывается;
    после смены сета результат копируется из страты с тем же составом (copied_from_stratum)."""
    __tablename__ = "prod_specs_analysis"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_set_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    marketplace: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(64))
    geo: Mapped[str] = mapped_column(String(128))

    stratum_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    stratum_label: Mapped[str] = mapped_column(String(512))
    selection_hash: Mapped[str] = mapped_column(String(64))  # отпечаток отобранных sku
    skus: Mapped[list] = mapped_column(JSONB)  # отобранные sku по порядку
    n_cards: Mapped[int] = mapped_column(Integer)

    model: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSONB)  # группы с описаниями и sku
    copied_from_stratum: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    analyzed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("stratum_id", name="uq_prod_specs_analysis_stratum"),
    )


class ProdSpecsHistory(Base):
    """История признаков товаров-маячков: по одной строке на страту за каждый недельный запуск.
    prod_specs_analysis хранит только последний анализ (новый заменяет прежний, а при том же
    составе карточек анализ вообще не пересчитывается), поэтому динамика признаков берётся
    отсюда. run_date - день запуска, analyzed_at - когда получен анализ, из которого взяты
    частоты (при том же составе карточек частоты те же, линия на графике плоская).
    Ссылки на сет и страту - UUID без внешнего ключа, база чужая. Строка остаётся после
    вывода сета: страты разных сетов связываются по подписи (stratum_label)."""
    __tablename__ = "prod_specs_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stratum_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    source_set_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True))
    marketplace: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(64))
    geo: Mapped[str] = mapped_column(String(128))
    stratum_label: Mapped[str] = mapped_column(String(512))

    run_date: Mapped[date] = mapped_column(Date)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime)
    n_cards: Mapped[int] = mapped_column(Integer)
    # признак -> [{value, count, share}], как result["frequencies"] анализа страты
    frequencies: Mapped[dict] = mapped_column(JSONB)

    __table_args__ = (
        UniqueConstraint("stratum_id", "run_date", name="uq_prod_specs_history_stratum_date"),
        Index("ix_prod_specs_history_series", "marketplace", "category", "geo", "run_date"),
    )