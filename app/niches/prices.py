# ---------- Цены ниши на маркетплейсе: раз в сутки по последнему замеру каждого аналога ----------
# Аналоги - самые близкие к референсу активные карточки ниши (их же показывает список аналогов).
# За прошедшие календарные сутки берётся последний замер с ценой у каждого из них, по этим
# ценам считаются три значения, как у групп по запросам: P25, медиана, P75.
#
#   python -m app.niches.prices                       # за вчера, все ниши
#   python -m app.niches.prices --date 2026-12-08     # за указанные сутки
import argparse
import logging
from datetime import date, datetime, timedelta
from uuid import UUID

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import policies
from app.db.session import SessionLocal
from app.niches import service
from app.niches.models import Niche, NichePrice, NicheStatus
from app.query_groups.prices import compute_prices

log = logging.getLogger(__name__)


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Сутки целиком: [полночь дня, полночь следующего дня)."""
    start = datetime(day.year, day.month, day.day)
    return start, start + timedelta(days=1)


def yesterday(now: datetime | None = None) -> date:
    return ((now or datetime.now()) - timedelta(days=1)).date()


def last_day_prices(connector, skus: list[int], day: date) -> dict[int, float]:
    """Последняя цена (card_price) каждой карточки среди замеров за сутки day: sku -> цена.
    Замеры без цены и с нулевой ценой не учитываются; нет подходящего замера - нет цены."""
    if not skus:
        return {}
    start, end = day_bounds(day)
    df = connector.get_measurements(sorted(skus), date_from=start, date_to=end)
    df = df[df["card_price"].notna() & (df["card_price"] > 0)]
    if df.empty:
        return {}
    last = df.sort_values("parsed_at").groupby("sku").tail(1)
    return {int(r.sku): float(r.card_price) for r in last.itertuples()}


def analog_skus(connector, niche_id: UUID) -> list[int]:
    cards = connector.get_niche_cards(str(niche_id))
    top = service.top_analogs(cards)
    return [int(s) for s in top["sku"].dropna().unique()]


def recalc_niche(session: Session, connector, niche_id: UUID, day: date) -> NichePrice:
    """Цены ниши за сутки day; повторный расчёт за те же сутки заменяет строку."""
    prices = last_day_prices(connector, analog_skus(connector, niche_id), day)
    values = list(prices.values())
    result = (compute_prices(values) if len(values) >= policies.NICHE_PRICE_MIN_PRICED
              else (None, None, None))
    session.execute(delete(NichePrice).where(NichePrice.niche_id == niche_id,
                                             NichePrice.price_date == day))
    row = NichePrice(niche_id=niche_id, price_date=day, n_cards=len(values),
                     price_p25=result[0], price_median=result[1], price_p75=result[2])
    session.add(row)
    session.commit()
    log.info("Цены ниши %s за %s: карточек с ценой %d, цены %s", niche_id, day, len(values), result)
    return row


def recalc_daily(day: date | None = None) -> int:
    """Планировщик, раз в сутки: цены за прошедшие сутки (или за day) у всех принятых ядром ниш
    с завершённым подбором карточек. Сбой одной ниши остальные не останавливает.
    Возвращает число пересчитанных ниш."""
    day = day or yesterday()
    done = 0
    connector = service._core_connector()
    with SessionLocal() as session:
        niches = session.scalars(select(Niche).where(
            Niche.status == NicheStatus.SUBMITTED, Niche.core_status == "active")).all()
        for niche in niches:
            try:
                recalc_niche(session, connector, niche.id, day)
                done += 1
            except Exception as e:
                session.rollback()
                log.warning("Цены ниши %s за %s не посчитаны: %s", niche.id, day, e)
    log.info("Цены ниш за %s: пересчитано %d", day, done)
    return done


def latest(session: Session, niche_id: UUID) -> NichePrice | None:
    """Последний расчёт цен ниши (за самые свежие сутки)."""
    return session.scalar(select(NichePrice).where(NichePrice.niche_id == niche_id)
                          .order_by(NichePrice.price_date.desc()).limit(1))


def main() -> None:
    parser = argparse.ArgumentParser(description="Цены ниш за сутки")
    parser.add_argument("--date", type=date.fromisoformat, default=None,
                        help="сутки расчёта YYYY-MM-DD (по умолчанию - вчера)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print("ниш пересчитано:", recalc_daily(args.date))


if __name__ == "__main__":
    main()
