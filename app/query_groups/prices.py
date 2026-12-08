# ---------- Группы по запросам: цены группы (три уровня), их история, карточки группы ----------
import logging
from datetime import datetime, timedelta
from uuid import UUID

import numpy as np
import pandas as pd
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import policies
from app.db.session import SessionLocal
from app.query_groups import service
from app.query_groups.models import GroupStatus, QueryGroup, QueryGroupPrice
from app.query_groups.service import GroupError
from app.users.models import User

log = logging.getLogger(__name__)


# ---------- 1. Расчёт ----------
def compute_prices(values: list[float]) -> tuple[float, float, float]:
    """Три цены группы: низкая - P25, средняя - медиана, средне-высокая - P75
    (линейная интерполяция), с точностью до копеек."""
    p25, median, p75 = np.percentile(values, [25, 50, 75])
    return round(float(p25), 2), round(float(median), 2), round(float(p75), 2)


def window_start(group: QueryGroup) -> datetime:
    """С какого момента замеры считаются свежими для цен группы: с начала недельного раунда
    ядра. Раунда ещё не было (первый подбор) или отметка начала позже отметки «набор
    закончен» (уже идёт следующий раунд) - QUERY_GROUP_PRICE_WINDOW_DAYS суток до отметки
    «набор закончен»."""
    started, finished = group.cycle_started_at, group.cycle_finished_at
    if started is not None and started <= finished:
        return started
    return finished - timedelta(days=policies.QUERY_GROUP_PRICE_WINDOW_DAYS)


def last_prices(connector, skus: list[int],
                date_from: datetime) -> dict[int, tuple[float, datetime]]:
    """Последняя цена (card_price) каждой карточки среди замеров не раньше date_from:
    sku -> (цена, время замера). Замеры без цены и с нулевой ценой не учитываются;
    у карточки без подходящего замера цены нет."""
    if not skus:
        return {}
    df = connector.get_measurements(sorted(skus), date_from=date_from)
    df = df[df["card_price"].notna()]
    df = df[df["card_price"] > 0]
    if df.empty:
        return {}
    last = df.sort_values("parsed_at").groupby("sku").tail(1)
    return {int(r.sku): (float(r.card_price), pd.Timestamp(r.parsed_at).to_pydatetime())
            for r in last.itertuples()}


def _live_cards(connector, group_id: UUID) -> pd.DataFrame:
    cards = connector.get_query_group_cards(str(group_id))
    return cards[(cards["state"] == "live") & cards["sku"].notna()]


def recalc_group(session: Session, connector, group: QueryGroup) -> QueryGroupPrice:
    """Один пересчёт группы по живым карточкам её состава в ядре; результат - в историю.
    В расчёт идут только свежие замеры (window_start). Карточек со свежей ценой меньше
    QUERY_GROUP_MIN_PRICED - строка без цен (чтобы не считать заново до следующей отметки ядра)."""
    skus = [int(s) for s in _live_cards(connector, group.id)["sku"].unique()]
    values = [price for price, _ in last_prices(connector, skus, window_start(group)).values()]
    prices = (compute_prices(values) if len(values) >= policies.QUERY_GROUP_MIN_PRICED
              else (None, None, None))
    row = QueryGroupPrice(group_id=group.id, cycle_finished_at=group.cycle_finished_at,
                          n_cards=len(values), price_p25=prices[0], price_median=prices[1],
                          price_p75=prices[2])
    session.add(row)
    session.commit()
    log.info("Цены группы %s пересчитаны: карточек с ценой %d, цены %s",
             group.id, len(values), prices)
    return row


def recalc_due() -> int:
    """Планировщик: пересчитывает группы, у которых отметка ядра «набор закончен»
    новее, чем в последнем пересчёте (или пересчётов ещё не было). Возвращает число
    пересчитанных групп. Сбой одной группы (ClickHouse, база ядра) остальные не останавливает:
    у неё нет новой строки, и она попадёт в следующий запуск."""
    done = 0
    with SessionLocal() as session:
        last = (select(QueryGroupPrice.group_id,
                       func.max(QueryGroupPrice.cycle_finished_at).label("last_cycle"))
                .group_by(QueryGroupPrice.group_id).subquery())
        due = session.scalars(
            select(QueryGroup).outerjoin(last, last.c.group_id == QueryGroup.id)
            .where(QueryGroup.status == GroupStatus.SUBMITTED,
                   QueryGroup.cycle_finished_at.is_not(None),
                   or_(last.c.last_cycle.is_(None),
                       QueryGroup.cycle_finished_at > last.c.last_cycle))
            .order_by(QueryGroup.cycle_finished_at)).all()
        if not due:
            return 0
        connector = service._core_connector()
        for group in due:
            try:
                recalc_group(session, connector, group)
                done += 1
            except Exception as e:
                session.rollback()
                log.warning("Цены группы %s не пересчитаны: %s", group.id, e)
    return done


# ---------- 2. Чтение для API ----------
def latest_for_groups(session: Session, group_ids: list[UUID]) -> dict[UUID, QueryGroupPrice]:
    """Последний пересчёт каждой из групп (по отметке ядра); группы без пересчётов не попадают."""
    if not group_ids:
        return {}
    rows = session.scalars(
        select(QueryGroupPrice).where(QueryGroupPrice.group_id.in_(group_ids))
        .distinct(QueryGroupPrice.group_id)
        .order_by(QueryGroupPrice.group_id, QueryGroupPrice.cycle_finished_at.desc()))
    return {r.group_id: r for r in rows}


def history(session: Session, user: User, group_id: UUID) -> list[QueryGroupPrice]:
    """Все пересчёты своей группы от старых к новым - точки графика трёх линий."""
    group = service.get_own(session, user, group_id)
    return list(session.scalars(
        select(QueryGroupPrice).where(QueryGroupPrice.group_id == group.id)
        .order_by(QueryGroupPrice.cycle_finished_at)))


def group_cards(session: Session, user: User, group_id: UUID,
                now: datetime | None = None) -> list[dict]:
    """Живые карточки своей группы: наименование, ссылка, последняя известная цена и время её
    замера (не старше QUERY_GROUP_CARD_PRICE_DAYS суток, иначе пусто). По наименованию.
    Это справочная цена для показа; в расчёт цен группы входят только свежие замеры."""
    group = service.get_own(session, user, group_id)
    try:
        connector = service._core_connector()
        cards = _live_cards(connector, group.id)
        prices = last_prices(connector, [int(s) for s in cards["sku"].unique()],
                             (now or datetime.now())
                             - timedelta(days=policies.QUERY_GROUP_CARD_PRICE_DAYS))
    except Exception as e:
        log.warning("Состав группы %s из ядра не получен: %s", group.id, e)
        raise GroupError(503, "Данные ядра сейчас недоступны, попробуйте позже")
    out = []
    for r in cards.sort_values("name", kind="stable").itertuples():
        price, measured_at = prices.get(int(r.sku), (None, None))
        out.append({"sku": str(int(r.sku)),
                    "name": None if pd.isna(r.name) else str(r.name),
                    "url": None if pd.isna(r.url) else str(r.url),
                    "last_price": price, "last_price_at": measured_at})
    return out