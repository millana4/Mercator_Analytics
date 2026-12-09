# ---------- Цены ниши: аналоги, последний замер за сутки, три цены ----------
from datetime import date, datetime
from uuid import uuid4

import pandas as pd

from app.config import policies
from app.niches import prices, service


def _cards() -> pd.DataFrame:
    n = policies.NICHE_ANALOGS_LIMIT + 5
    return pd.DataFrame({
        "sku": list(range(1, n + 1)),
        "status": ["active"] * n,
        "similarity": [1 - i / 100 for i in range(n)],   # чем меньше sku, тем ближе
    })


class _Connector:
    def __init__(self, cards: pd.DataFrame, measurements: pd.DataFrame):
        self._cards, self._m = cards, measurements
        self.asked = None

    def get_niche_cards(self, niche_id):
        return self._cards

    def get_measurements(self, skus, date_from=None, date_to=None):
        self.asked = (sorted(skus), date_from, date_to)
        m = self._m[self._m["sku"].isin(skus)]
        m = m[(m["parsed_at"] >= date_from) & (m["parsed_at"] < date_to)]
        return m


def test_top_analogs_are_the_closest_active_cards():
    cards = _cards()
    cards.loc[0, "status"] = "dropped"            # выбывшая не входит
    cards.loc[1, "similarity"] = None             # без близости не входит
    top = service.top_analogs(cards)
    assert len(top) == policies.NICHE_ANALOGS_LIMIT
    assert 1 not in set(top["sku"]) and 2 not in set(top["sku"])
    assert list(top["similarity"]) == sorted(top["similarity"], reverse=True)


def test_last_price_of_the_day_per_card():
    day = date(2026, 12, 8)
    m = pd.DataFrame({
        "sku": [1, 1, 1, 2, 2, 3, 4],
        "parsed_at": pd.to_datetime([
            "2026-12-08 01:00", "2026-12-08 23:00", "2026-12-09 00:30",   # sku 1: последний за сутки - 23:00
            "2026-12-08 10:00", "2026-12-08 12:00",                       # sku 2: у последнего нет цены
            "2026-12-07 23:59",                                           # sku 3: не те сутки
            "2026-12-08 05:00"]),
        "card_price": [100.0, 120.0, 999.0, 50.0, None, 70.0, 0.0],
    })
    conn = _Connector(_cards(), m)
    got = prices.last_day_prices(conn, [1, 2, 3, 4], day)
    # без цены (None) и с нулём замер не учитывается, берётся предыдущий замер с ценой
    assert got == {1: 120.0, 2: 50.0}
    assert conn.asked[1:] == (datetime(2026, 12, 8), datetime(2026, 12, 9))


def test_day_bounds_and_yesterday():
    assert prices.day_bounds(date(2026, 12, 8)) == (datetime(2026, 12, 8), datetime(2026, 12, 9))
    assert prices.yesterday(datetime(2026, 12, 9, 1, 10)) == date(2026, 12, 8)


class _Session:
    def __init__(self):
        self.added, self.executed = [], 0

    def execute(self, *_):
        self.executed += 1

    def add(self, row):
        self.added.append(row)

    def commit(self):
        pass


def _recalc(n_priced: int):
    cards = _cards()
    skus = list(service.top_analogs(cards)["sku"])[:n_priced]
    m = pd.DataFrame({"sku": skus,
                      "parsed_at": pd.to_datetime(["2026-12-08 12:00"] * len(skus)),
                      "card_price": [float(100 + i) for i in range(len(skus))]})
    session = _Session()
    row = prices.recalc_niche(session, _Connector(cards, m), uuid4(), date(2026, 12, 8))
    return session, row


def test_three_prices_from_the_analogs():
    n = policies.NICHE_PRICE_MIN_PRICED
    session, row = _recalc(n)
    assert row.n_cards == n and row.price_date == date(2026, 12, 8)
    assert row.price_p25 < row.price_median < row.price_p75
    assert session.executed == 1 and session.added == [row]   # прежняя строка суток удалена


def test_too_few_priced_cards_give_no_prices():
    _, row = _recalc(policies.NICHE_PRICE_MIN_PRICED - 1)
    assert row.n_cards == policies.NICHE_PRICE_MIN_PRICED - 1
    assert (row.price_p25, row.price_median, row.price_p75) == (None, None, None)
