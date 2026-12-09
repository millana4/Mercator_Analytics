# ---------- Фиксированные выборки: состав карточек в каждой точке расчёта ----------
# Выборка подбирается один раз - в точке расчёта - и записывается в запуск. Больше она не
# меняется: прошлые точки считаются по тем карточкам, что были отобраны тогда. Меняться
# может только результат (есть событие, сколько участников) - если поменяли параметры
# алгоритма: каждый новый запуск пересчитывает весь ряд по сохранённым выборкам.
from dataclasses import dataclass

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AnalysisRun


@dataclass(frozen=True)
class SampleRow:
    """Выборка одного запуска. Действует на точки сетки (after; grid_point_at];
    after = None - с начала ряда (первый запуск среза: прошлое до него фиксируется
    по его выборке)."""
    grid_point_at: pd.Timestamp
    after: pd.Timestamp | None
    card_ids: frozenset[str]


@dataclass
class SamplePlan:
    """Выборки среза на этот запуск: сохранённые прошлые + выборка текущей точки."""
    rows: list[SampleRow]
    current: SampleRow

    def all_card_ids(self) -> set[str]:
        return set().union(*(r.card_ids for r in self.rows)) if self.rows else set()


class SampleHistory:
    """Сохранённые выборки срезов (уровень, ключ, алгоритм) одного сета или ниши."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], list[SampleRow]] = {}

    def add(self, level: str, level_key: str, algorithm: str, row: SampleRow) -> None:
        rows = self._rows.setdefault((level, level_key, algorithm), [])
        rows.append(row)
        rows.sort(key=lambda r: r.grid_point_at)

    def card_ids(self) -> set[str]:
        """Все карточки всех сохранённых выборок: их замеры нужны для пересчёта ряда,
        даже если карточка уже выбыла из сета."""
        out: set[str] = set()
        for rows in self._rows.values():
            for r in rows:
                out |= r.card_ids
        return out

    @classmethod
    def load(cls, session: Session, source_set_id) -> "SampleHistory":
        history = cls()
        rows = session.execute(
            select(AnalysisRun.level, AnalysisRun.level_key, AnalysisRun.algorithm,
                   AnalysisRun.grid_point_at, AnalysisRun.sample_after, AnalysisRun.card_ids)
            .where(AnalysisRun.source_set_id == source_set_id,
                   AnalysisRun.card_ids.is_not(None))).all()
        for level, key, algorithm, point, after, ids in rows:
            history.add(level, key, algorithm, SampleRow(
                grid_point_at=pd.Timestamp(point),
                after=None if after is None else pd.Timestamp(after),
                card_ids=frozenset(str(i) for i in ids)))
        return history

    def plan(self, level: str, level_key: str, algorithm: str, grid_point_at,
             selected: list[str]) -> SamplePlan:
        """Выборки среза на точку grid_point_at.

        Выборка точки - свежеотобранная (selected). Исключение - повторный запуск за ту же
        точку: берётся записанная тогда выборка, а не новый отбор.
        Прошлые выборки - все записанные раньше этой точки. Новая выборка действует
        на точки после последней записанной (если запуски пропускались - и на пропущенные);
        у первого запуска среза after = None: прошлое до него считается по его выборке."""
        point = pd.Timestamp(grid_point_at)
        rows = self._rows.get((level, level_key, algorithm), [])
        before = [r for r in rows if r.grid_point_at < point]
        same = next((r for r in rows if r.grid_point_at == point), None)
        if same is not None:
            current = same
        else:
            after = before[-1].grid_point_at if before else None
            current = SampleRow(point, after, frozenset(str(i) for i in selected))
        return SamplePlan(rows=before + [current], current=current)


def member_mask(df: pd.DataFrame, rows: list[SampleRow]) -> pd.Series:
    """Строки панели (карточка, точка), входящие в выборку своей точки."""
    mask = pd.Series(False, index=df.index)
    card = df["card_id"].astype(str)
    for r in rows:
        m = card.isin(r.card_ids) & (df["parsed_at"] <= r.grid_point_at)
        if r.after is not None:
            m &= df["parsed_at"] > r.after
        mask |= m
    return mask
