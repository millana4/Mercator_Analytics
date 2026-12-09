# ---------- Выведенные сеты: расчёт на последней точке до выведения ----------
# Сет, выведенный из показа (retired), больше не считается каждый запуск. Но его последний расчёт
# - кривая рынка и сигналы за время, пока он был активным, - показывается на графиках категории
# и подкатегории рядом с текущим сетом. Если такого расчёта в базе ещё нет (локально сет
# выведен до первого запуска), он считается один раз: по точке сетки, предшествующей выведению,
# и по составу карточек на тот момент. Если расчёт был (сервер считал сет, пока он был активен),
# он не трогается.
import logging
from datetime import datetime
from uuid import UUID

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.backfill_samples import cards_as_of
from app.db.models import AnalysisRun

logger = logging.getLogger(__name__)


class AsOfConnector:
    """Коннектор, у которого состав карточек сета - на момент point (создана не позже,
    не выбыла к этому моменту). Остальное отдаётся как есть."""

    def __init__(self, inner, point: datetime):
        self._inner = inner
        self._point = pd.Timestamp(point)

    def get_cards(self, set_id: str) -> pd.DataFrame:
        return cards_as_of(self._inner.get_cards(set_id), self._point)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def final_point(set_row: pd.Series, grid_point_of) -> datetime | None:
    """Последняя точка сетки не позже вывода сета; None - момент вывода неизвестен.
    grid_point_of - функция «момент -> ближайшая прошедшая точка сетки»."""
    retired_at = set_row["retired_at"]
    if pd.isna(retired_at):
        return None
    return grid_point_of(pd.Timestamp(retired_at).to_pydatetime())


def already_calculated(session: Session, set_id: str, point: datetime) -> bool:
    """Есть ли у сета снепшоты на этой точке сетки."""
    return session.scalar(select(AnalysisRun.id).where(
        AnalysisRun.source_set_id == UUID(str(set_id)),
        AnalysisRun.grid_point_at == point).limit(1)) is not None
