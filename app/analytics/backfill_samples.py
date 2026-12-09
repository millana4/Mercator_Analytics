# ---------- Восстановление выборок прошлых точек: один раз, задним числом ----------
# До введения фиксации выборка нигде не записывалась. Здесь она восстанавливается для каждого
# уже посчитанного запуска: в точке t отбор идёт так же, как при расчёте, но по составу
# карточек на тот момент (создана не позже t, не выбыла к t) и по замерам до t.
# Результат пишется в прежние запуски (analysis_run.card_ids / sample_after); события и кривые
# этих запусков не меняются - пересчитает следующий обычный запуск, уже по выборкам.
# Порог числа карточек (гейт) при восстановлении не применяется: запуск уже был успешным,
# а тогдашний порог мог быть иным Текущий порог
# применит обычный расчёт - точки с меньшим срезом просто не войдут в события и кривую.
#
#   python -m app.analytics.backfill_samples --dry-run   # только посчитать и показать
#   python -m app.analytics.backfill_samples             # записать
import argparse
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from app.analytics.active_sets import CALC_STATUSES
from app.analytics.algorithms import ewma, macd
from app.analytics.selection import select_for_category, select_for_niche, select_for_subcategory
from app.connectors import schema
from app.db.models import AnalysisRun
from app.etl.regularize import attach_to_cards, build_regular_panel

logger = logging.getLogger(__name__)

MODULES = {m.ALGORITHM: m for m in (ewma, macd)}
KNOWN_STATUSES = ("active", "dropped")   # candidate и прочие в выборку не попадали
SANITY_SHARE = 0.9   # восстановленная выборка не меньше 90% от n_cards запуска, иначе данные неполные

# (уровень, ключ среза, алгоритм) -> точки сетки, для которых нужна выборка
Needed = dict[tuple[str, str, str], list[pd.Timestamp]]
# (уровень, ключ среза, алгоритм, точка) -> id карточек выборки
Samples = dict[tuple[str, str, str, pd.Timestamp], list[str]]


@dataclass
class Stats:
    restored: int = 0
    insufficient: int = 0           # отбор по данным на тот момент не набрал карточек - выборки нет
    suspicious: int = 0             # выборка заметно меньше n_cards запуска - данные неполные
    chain_fixed: int = 0
    skipped_already: int = 0
    slices: set = field(default_factory=set)


def cards_as_of(cards: pd.DataFrame, point: pd.Timestamp) -> pd.DataFrame:
    """Состав на момент point: active - карточка уже была в сете (создана / добавлена в нишу)
    и ещё не выбыла; остальные - dropped. Карточки других статусов (candidate) отбрасываются."""
    c = cards[cards["status"].isin(KNOWN_STATUSES)].copy()
    start = c["created_at"]
    if "added_at" in c.columns:
        start = pd.concat([c["created_at"], c["added_at"]], axis=1).max(axis=1)
    present = (start.isna() | (start <= point)) & (c["dropped_at"].isna() | (c["dropped_at"] > point))
    c["status"] = np.where(present, "active", "dropped")
    return c


def _panel_for(connector, cards: pd.DataFrame, last_point: pd.Timestamp) -> pd.DataFrame:
    """Панель по всем карточкам состава (в том числе выбывшим): строки до t не зависят от того,
    когда панель обрезана, поэтому она строится один раз до последней нужной точки."""
    known = cards[cards["status"].isin(KNOWN_STATUSES)]
    skus = known["sku"].dropna().astype(int).tolist()
    if not skus:
        return build_regular_panel(schema.empty(schema.MEASUREMENTS), date_to=last_point)
    measurements = attach_to_cards(connector.get_measurements(skus), known,
                                   keep_card_ids=set(known["card_id"].astype(str)))
    return build_regular_panel(measurements, date_to=last_point)


def _points(needed: Needed) -> list[pd.Timestamp]:
    return sorted({p for pts in needed.values() for p in pts})


def reconstruct_set(connector, set_row: pd.Series, assignment, needed: Needed) -> Samples:
    """Выборки категории и подкатегорий сета в нужных точках."""
    set_id = set_row["set_id"]
    strata = connector.get_strata(set_id)
    cards = connector.get_cards(set_id)
    points = _points(needed)
    if not points:
        return {}
    panel = _panel_for(connector, cards, points[-1])
    keys = {f"{title} ({gender}, слой {layer})": (gender, layer, title)
            for gender, layer, title in assignment.tracked_subcategories()}

    out: Samples = {}
    for point in points:
        cards_t = cards_as_of(cards, point)
        for (level, level_key, algorithm), pts in needed.items():
            if point not in pts:
                continue
            min_points = MODULES[algorithm].PARAMS.min_points
            if level == "category":
                sel = select_for_category(assignment, strata, cards_t, panel,
                                          min_points=min_points,
                                          min_cards=0, as_of=point)
            elif level == "subcategory" and level_key in keys:
                sel = select_for_subcategory(keys[level_key], strata, cards_t, panel,
                                             min_points=min_points,
                                             min_cards=0, as_of=point)
            else:
                continue
            if sel.sufficient:
                out[(level, level_key, algorithm, point)] = [str(i) for i in sel.card_ids]
    return out


def reconstruct_niche(connector, niche_row: pd.Series, needed: Needed) -> Samples:
    """Выборки ниши в нужных точках."""
    niche_id = niche_row["niche_id"]
    cards = connector.get_niche_cards(niche_id)
    points = _points(needed)
    if not points or cards.empty:
        return {}
    panel = _panel_for(connector, cards, points[-1])
    if panel.empty:
        return {}
    target = int(niche_row["target_count"])
    out: Samples = {}
    for point in points:
        cards_t = cards_as_of(cards, point)
        for (level, level_key, algorithm), pts in needed.items():
            if level != "niche" or point not in pts:
                continue
            sel = select_for_niche(cards_t, panel, target_count=target,
                                   min_points=MODULES[algorithm].PARAMS.min_points,
                                   min_cards=0, as_of=point)
            if sel.sufficient:
                out[(level, level_key, algorithm, point)] = [str(i) for i in sel.card_ids]
    return out


def _runs(session: Session, source_set_id: UUID) -> list[AnalysisRun]:
    return list(session.scalars(
        select(AnalysisRun).options(undefer(AnalysisRun.card_ids))
        .where(AnalysisRun.source_set_id == source_set_id,
               AnalysisRun.algorithm.in_(list(MODULES)))
        .order_by(AnalysisRun.level, AnalysisRun.level_key, AnalysisRun.algorithm,
                  AnalysisRun.grid_point_at)))


def needed_points(runs: list[AnalysisRun]) -> Needed:
    """Запуски без выборки, по которым расчёт был успешным: для них выборку и восстанавливаем."""
    needed: Needed = defaultdict(list)
    for r in runs:
        if r.card_ids is None and r.sufficient:
            needed[(r.level, r.level_key, r.algorithm)].append(pd.Timestamp(r.grid_point_at))
    return dict(needed)


def apply_samples(runs: list[AnalysisRun], samples: Samples, stats: Stats) -> None:
    """Пишет выборки в запуски и выстраивает цепочку sample_after по каждому срезу:
    выборка действует на точки после предыдущей записанной. Уже существующая выборка
    (первый запуск после введения фиксации, after = NULL) продолжает цепочку: её after
    становится последней восстановленной точкой, иначе прошлое осталось бы за ней."""
    by_slice: dict[tuple[str, str, str], list[AnalysisRun]] = defaultdict(list)
    for r in runs:
        by_slice[(r.level, r.level_key, r.algorithm)].append(r)

    for key, rows in by_slice.items():
        last: pd.Timestamp | None = None
        for r in sorted(rows, key=lambda x: x.grid_point_at):
            point = pd.Timestamp(r.grid_point_at)
            if r.card_ids is not None:
                stats.skipped_already += 1
                if r.sample_after is None and last is not None:
                    r.sample_after = last.to_pydatetime()
                    stats.chain_fixed += 1
                last = point
                continue
            ids = samples.get((*key, point))
            if ids is None:
                if r.sufficient:
                    stats.insufficient += 1
                continue
            if len(ids) < SANITY_SHARE * (r.n_cards or 0):
                # выборка не может быть заметно меньше, чем было карточек в расчёте тогда:
                # значит, в источнике неполные замеры (не тот файл) - ничего не пишем
                stats.suspicious += 1
                continue
            r.card_ids = [UUID(i) for i in ids]
            r.sample_after = None if last is None else last.to_pydatetime()
            last = point
            stats.restored += 1
            stats.slices.add(key)


def run(*, dry_run: bool = False) -> Stats:
    from app.analytics.runner import NICHE_SKIPPED_STATUSES, load_assignment
    from app.config.settings import get_settings
    from app.connectors.factory import get_connector
    from app.db.session import SessionLocal

    settings = get_settings()
    connector = get_connector()
    stats = Stats()

    sets = connector.get_sets()
    for _, row in sets[sets["status"].isin(CALC_STATUSES)].iterrows():
        assignment = load_assignment(connector, row, settings.mock_data_dir)
        if assignment is None:
            continue
        with SessionLocal() as session:
            runs = _runs(session, UUID(str(row["set_id"])))
            needed = needed_points(runs)
            logger.info("Сет %s / %s: запусков без выборки %d",
                        row["category"], row["set_id"], sum(len(v) for v in needed.values()))
            samples = reconstruct_set(connector, row, assignment, needed)
            apply_samples(runs, samples, stats)
            session.rollback() if dry_run else session.commit()

    try:
        niches = connector.get_niches()
    except Exception:
        logger.exception("Не удалось получить ниши - ниши пропущены")
        niches = pd.DataFrame(columns=["status"])
    for _, row in niches[~niches["status"].isin(NICHE_SKIPPED_STATUSES)].iterrows():
        with SessionLocal() as session:
            runs = _runs(session, UUID(str(row["niche_id"])))
            needed = needed_points(runs)
            if not needed:
                continue
            samples = reconstruct_niche(connector, row, needed)
            apply_samples(runs, samples, stats)
            session.rollback() if dry_run else session.commit()
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Восстановить выборки прошлых запусков задним числом")
    parser.add_argument("--dry-run", action="store_true", help="посчитать и показать, не записывая")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    s = run(dry_run=args.dry_run)
    print(f"{'ПРОБНЫЙ ПРОГОН, в базу ничего не записано. ' if args.dry_run else ''}"
          f"Восстановлено выборок: {s.restored}; без выборки (на тот момент не хватало "
          f"карточек): {s.insufficient}; отброшено как подозрительные (неполные данные): "
          f"{s.suspicious}; уже были: {s.skipped_already}; "
          f"цепочка исправлена: {s.chain_fixed}; срезов: {len(s.slices)}")


if __name__ == "__main__":
    main()
