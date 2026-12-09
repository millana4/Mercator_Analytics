# ---------- Фиксированные выборки: прошлое не меняется, меняется только результат ----------
import pandas as pd

from app.analytics.samples import SampleHistory, SampleRow, member_mask
from app.analytics.service import run_for_niche
from app.connectors import schema

NICHE_ID = "aaaaaaaa-0000-0000-0000-000000000001"
START = pd.Timestamp("2026-08-01 00:37")
N_POINTS = 40
DROP_AT = 20          # на этом шаге цена всех карточек падает на 10%


def _t(k: int) -> pd.Timestamp:
    return START + pd.Timedelta(hours=12 * k)


def _cid(i: int) -> str:
    return f"00000000-0000-0000-0000-{i:012d}"


def _row(**kw):
    return pd.Series({"niche_id": NICHE_ID, "marketplace": "ozon", "category": "kids_clothing",
                      "geo": "Санкт-Петербург", "status": "active",
                      "search_query": "платье", "error": None, "target_count": 30,
                      "plan_count": 40, **kw})


def _cards(n=40, dropped=()):
    rows = [{"niche_id": NICHE_ID, "card_id": _cid(i), "stratum_id": None, "sku": 1000 + i,
             "name": f"Товар {i}", "url": f"https://example.com/{i}", "collection": None,
             "status": "dropped" if i in dropped else "active", "created_at": "2026-08-01",
             "dropped_at": None, "out_of_stock_since": None, "last_measured_at": None,
             "added_at": "2026-08-01", "similarity": 0.99 - i * 0.001} for i in range(n)]
    return schema.conform(pd.DataFrame(rows), schema.NICHE_CARDS)


def _measurements(n=40):
    rows = []
    for i in range(n):
        for k in range(N_POINTS):
            price = 1000.0 * (1 + 0.001 * ((i + k) % 3)) * (0.9 if k >= DROP_AT else 1.0)
            rows.append({"card_id": _cid(i), "sku": 1000 + i, "parsed_at": _t(k),
                         "geo": "Санкт-Петербург", "card_price": price, "price": None,
                         "original_price": None, "quantity": 5, "rating": 4.9,
                         "reviews_count": 100, "parser_id": "test"})
    return schema.conform(pd.DataFrame(rows), schema.MEASUREMENTS)


class Conn:
    def __init__(self, cards, measurements):
        self.cards, self.measurements = cards, measurements

    def get_niche_cards(self, niche_id):
        return self.cards

    def get_measurements(self, skus, date_from=None, date_to=None):
        m = self.measurements
        return m[m["sku"].isin(skus)].reset_index(drop=True)


def _remember(history: SampleHistory, results, point):
    for r in results:
        if r.card_ids:
            history.add(r.level, r.level_key, r.algorithm, SampleRow(
                pd.Timestamp(point), None if r.sample_after is None else pd.Timestamp(r.sample_after),
                frozenset(r.card_ids)))


def _ewma(results):
    return next(r for r in results if r.algorithm == "EWMA")


def _event_sig(result, until):
    ev = result.events
    return [(e["direction"], e["start_at"], e["end_at"], len(e["participants"]))
            for _, e in ev.iterrows() if e["end_at"] <= until]


# ---------- план выборок ----------
def test_first_run_covers_whole_series_next_runs_cover_after_previous():
    history = SampleHistory()
    first = history.plan("niche", "n", "EWMA", _t(30), ["a", "b"])
    assert first.current.after is None and first.current.card_ids == {"a", "b"}
    history.add("niche", "n", "EWMA", first.current)

    second = history.plan("niche", "n", "EWMA", _t(31), ["b", "c"])
    assert second.current.after == _t(30)                 # точка 31 - выборка {b, c}
    assert [r.card_ids for r in second.rows] == [{"a", "b"}, {"b", "c"}]
    assert second.all_card_ids() == {"a", "b", "c"}


def test_same_point_rerun_keeps_recorded_sample():
    history = SampleHistory()
    history.add("niche", "n", "EWMA", SampleRow(_t(30), None, frozenset({"a", "b"})))
    again = history.plan("niche", "n", "EWMA", _t(30), ["x", "y", "z"])
    assert again.current.card_ids == {"a", "b"}           # новый отбор не подменяет записанный


def test_member_mask_selects_cards_of_each_points_sample():
    df = pd.DataFrame({"card_id": ["a", "b", "a", "b", "c"],
                       "parsed_at": [_t(0), _t(0), _t(1), _t(1), _t(1)]})
    rows = [SampleRow(_t(0), None, frozenset({"a"})),
            SampleRow(_t(1), _t(0), frozenset({"b", "c"}))]
    assert member_mask(df, rows).tolist() == [True, False, False, True, True]


# ---------- расчёт: прошлое не меняется при смене состава карточек ----------
def _scenario():
    """T1 - 30-я точка (событие падения цены на 20-й уже закончилось); T2 - 39-я,
    за это время самые близкие к референсу карточки выбыли из ниши."""
    t1, t2 = _t(30), _t(39)
    meas = _measurements()
    first = run_for_niche(Conn(_cards(), meas), _row(), t1)
    history = SampleHistory()
    _remember(history, first, t1)
    gone = Conn(_cards(dropped=range(0, 12)), meas)
    return t1, t2, first, history, gone


def test_past_events_do_not_change_when_cards_leave():
    t1, t2, first, history, gone = _scenario()
    assert _event_sig(_ewma(first), t1), "в исходных данных должно быть событие"

    frozen = run_for_niche(gone, _row(), t2, samples=history)
    assert _event_sig(_ewma(frozen), t1) == _event_sig(_ewma(first), t1)

    # без сохранённых выборок прошлое перестраивалось бы по новому составу
    recalculated = run_for_niche(gone, _row(), t2)
    assert _event_sig(_ewma(recalculated), t1) != _event_sig(_ewma(first), t1)


def test_new_run_gets_own_sample_and_covers_points_after_previous():
    t1, t2, first, history, gone = _scenario()
    second = _ewma(run_for_niche(gone, _row(), t2, samples=history))
    assert second.sample_after == t1
    assert set(second.card_ids) != set(_ewma(first).card_ids)
    assert set(second.card_ids).isdisjoint({_cid(i) for i in range(12)})   # выбывшие не отобраны


def test_rerun_of_same_point_reuses_recorded_sample():
    t1, t2, first, history, gone = _scenario()
    again = _ewma(run_for_niche(gone, _row(), t1, samples=history))
    assert again.card_ids == _ewma(first).card_ids
    assert again.sample_after is None
