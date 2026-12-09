# ---------- Восстановление выборок задним числом ----------
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd

from app.analytics.backfill_samples import (Stats, apply_samples, cards_as_of, needed_points,
                                            reconstruct_niche)
from app.analytics.service import run_for_niche
from tests.unit.test_samples import Conn, _cards, _cid, _measurements, _row, _t, NICHE_ID


def test_cards_as_of_uses_created_and_dropped_dates():
    cards = pd.DataFrame({
        "card_id": ["new", "old", "gone", "cand"], "sku": [1, 2, 3, 4],
        "status": ["active", "active", "dropped", "candidate"],
        "created_at": pd.to_datetime(["2026-10-10", "2026-09-01", "2026-09-01", "2026-09-01"]),
        "dropped_at": pd.to_datetime([None, None, "2026-10-05", None])})
    at = cards_as_of(cards, pd.Timestamp("2026-10-01"))
    assert dict(zip(at["card_id"], at["status"])) == {
        "new": "dropped",     # ещё не создана
        "old": "active",
        "gone": "active"}     # выбыла позже - в тот момент была в сете; candidate отброшена
    later = cards_as_of(cards, pd.Timestamp("2026-10-20"))
    assert dict(zip(later["card_id"], later["status"])) == {
        "new": "active", "old": "active", "gone": "dropped"}


def _run(level_key, alg, point, *, ids=None, after=None, sufficient=True, n_cards=1):
    return SimpleNamespace(level="category", level_key=level_key, algorithm=alg,
                           grid_point_at=pd.Timestamp(point), sufficient=sufficient,
                           card_ids=ids, sample_after=after, n_cards=n_cards)


def test_needed_points_only_successful_runs_without_sample():
    runs = [_run("c", "EWMA", "2026-09-01"), _run("c", "EWMA", "2026-09-02", ids=[uuid4()]),
            _run("c", "EWMA", "2026-09-03", sufficient=False)]
    assert needed_points(runs) == {("category", "c", "EWMA"): [pd.Timestamp("2026-09-01")]}


def test_apply_samples_builds_chain_and_fixes_first_recorded_run():
    a, b, c, cutover = (_run("c", "EWMA", d) for d in
                        ("2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"))
    cutover.card_ids, cutover.sample_after = [uuid4()], None   # первый запуск после введения фиксации
    ids = [str(uuid4())]
    samples = {("category", "c", "EWMA", pd.Timestamp(r.grid_point_at)): ids for r in (a, b, c)}
    stats = Stats()
    apply_samples([cutover, c, b, a], samples, stats)
    assert a.sample_after is None and b.sample_after == pd.Timestamp("2026-09-01")
    assert c.sample_after == pd.Timestamp("2026-09-02")
    assert cutover.sample_after == pd.Timestamp("2026-09-03")   # прошлое оставлено восстановленным
    assert (stats.restored, stats.chain_fixed) == (3, 1)


def test_apply_samples_counts_points_without_sample():
    a, b = _run("c", "EWMA", "2026-09-01"), _run("c", "EWMA", "2026-09-02")
    stats = Stats()
    apply_samples([a, b], {("category", "c", "EWMA", pd.Timestamp("2026-09-02")): [str(uuid4())]},
                  stats)
    assert a.card_ids is None and b.sample_after is None   # a пропущен - цепочка не начата
    assert (stats.restored, stats.insufficient) == (1, 1)


def test_reconstruct_niche_matches_run_and_keeps_later_dropped_cards():
    t1, t2 = _t(30), _t(39)
    meas = _measurements()
    first = next(r for r in run_for_niche(Conn(_cards(), meas), _row(), t1)
                 if r.algorithm == "EWMA")

    # карточки 0-11 выбыли позже t1, но раньше t2
    cards = _cards(dropped=range(12))
    cards["dropped_at"] = pd.Series([_t(35) if i < 12 else pd.NaT for i in range(40)])
    needed = {("niche", NICHE_ID, "EWMA"): [t1, t2]}
    out = reconstruct_niche(Conn(cards, meas), _row(), needed)

    assert set(out[("niche", NICHE_ID, "EWMA", t1)]) == set(first.card_ids)   # как при расчёте тогда
    assert set(out[("niche", NICHE_ID, "EWMA", t2)]).isdisjoint({_cid(i) for i in range(12)})


def test_apply_samples_rejects_sample_much_smaller_than_run_n_cards():
    # неполные замеры (не тот файл): отбор вернул 3 карточки, а в расчёте тогда было 199
    run = _run("c", "EWMA", "2026-09-01", n_cards=199)
    stats = Stats()
    apply_samples([run], {("category", "c", "EWMA", pd.Timestamp("2026-09-01")):
                          [str(uuid4()) for _ in range(3)]}, stats)
    assert run.card_ids is None
    assert (stats.restored, stats.suspicious) == (0, 1)
