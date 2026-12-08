# ---------- Группы по запросам: расчёт трёх цен и выбор последней цены карточки ----------
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from app.config import policies
from app.connectors import schema
from app.query_groups import prices
from app.query_groups.models import QueryGroup

FROM = datetime(2026, 12, 1)


class FakeMeasurements:
    """Коннектор с готовыми замерами; запоминает, с какой даты их просили."""

    def __init__(self, rows):
        self.rows = rows
        self.asked: dict = {}

    def get_measurements(self, skus, date_from=None, date_to=None):
        self.asked = {"skus": list(skus), "date_from": date_from}
        df = pd.DataFrame(self.rows, columns=["sku", "parsed_at", "card_price"])
        df = df[df["sku"].isin(skus)]
        if date_from is not None:
            df = df[pd.to_datetime(df["parsed_at"]) >= date_from]
        for col in schema.MEASUREMENTS:
            if col not in df.columns:
                df[col] = None
        return schema.conform(df, schema.MEASUREMENTS)


def test_three_prices_are_p25_median_p75():
    values = [float(v) for v in range(1, 41)]

    p25, median, p75 = prices.compute_prices(values)

    assert (p25, median, p75) == (10.75, 20.5, 30.25)
    assert [p25, median, p75] == [round(float(x), 2) for x in np.percentile(values, [25, 50, 75])]


def test_prices_are_rounded_to_kopecks():
    assert prices.compute_prices([100.0, 100.0, 101.0, 105.333333]) == (100.0, 100.5, 102.08)


def test_last_price_per_card_is_the_latest_measurement():
    rows = [(1, datetime(2026, 12, 1), 500.0), (1, datetime(2026, 12, 7), 450.0),
            (2, datetime(2026, 12, 5), 900.0)]

    result = prices.last_prices(FakeMeasurements(rows), [1, 2], FROM)

    assert result == {1: (450.0, datetime(2026, 12, 7)), 2: (900.0, datetime(2026, 12, 5))}


def test_empty_and_zero_prices_are_skipped_so_previous_fresh_price_is_used():
    rows = [(1, datetime(2026, 12, 2), 500.0), (1, datetime(2026, 12, 7), None),
            (1, datetime(2026, 12, 8), 0.0), (2, datetime(2026, 12, 7), None)]

    result = prices.last_prices(FakeMeasurements(rows), [1, 2], FROM)

    assert result == {1: (500.0, datetime(2026, 12, 2))}


def test_measurements_older_than_date_from_are_not_used():
    rows = [(1, datetime(2026, 11, 30), 500.0), (2, datetime(2026, 12, 1), 900.0)]

    result = prices.last_prices(FakeMeasurements(rows), [1, 2], FROM)

    assert result == {2: (900.0, datetime(2026, 12, 1))}       # у карточки 1 свежей цены нет


def test_measurements_are_requested_from_the_given_date():
    connector = FakeMeasurements([])

    assert prices.last_prices(connector, [2, 1], FROM) == {}

    assert connector.asked == {"skus": [1, 2], "date_from": FROM}


def test_no_skus_means_no_request():
    connector = FakeMeasurements([])

    assert prices.last_prices(connector, [], FROM) == {}
    assert connector.asked == {}


# ---------- Окно свежих замеров ----------
FINISHED = datetime(2026, 12, 8, 10, 0)


def test_window_starts_with_the_weekly_round():
    group = QueryGroup(cycle_started_at=datetime(2026, 12, 6, 4, 0), cycle_finished_at=FINISHED)

    assert prices.window_start(group) == datetime(2026, 12, 6, 4, 0)


def test_first_cycle_without_round_uses_days_before_the_mark():
    group = QueryGroup(cycle_started_at=None, cycle_finished_at=FINISHED)

    assert prices.window_start(group) == FINISHED - timedelta(
        days=policies.QUERY_GROUP_PRICE_WINDOW_DAYS)


def test_round_started_after_the_mark_is_ignored():
    # пересчёт запоздал, ядро уже начало следующий раунд: его начало к этой отметке не относится
    group = QueryGroup(cycle_started_at=datetime(2026, 12, 15, 4, 0), cycle_finished_at=FINISHED)

    assert prices.window_start(group) == FINISHED - timedelta(
        days=policies.QUERY_GROUP_PRICE_WINDOW_DAYS)