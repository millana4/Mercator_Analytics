# ---------- Выведенные сеты: выбор для графика и расчёт на последней точке до выведения ----------
from datetime import datetime

import pandas as pd

from app.analytics.active_sets import current_set_from_sets, retired_sets_from_sets
from app.analytics.retired import AsOfConnector, final_point

COMBO = ("kids_clothing", "Санкт-Петербург", "ozon")


def _sets() -> pd.DataFrame:
    return pd.DataFrame({
        "set_id": ["summer", "winter", "other"],
        "marketplace": ["ozon", "ozon", "ozon"],
        "category": ["kids_clothing", "kids_clothing", "clothing"],
        "geo": ["Санкт-Петербург"] * 3,
        "status": ["retired", "active", "active"],
        "activated_at": pd.to_datetime(["2026-09-08 16:17", "2026-11-10 13:15", "2026-07-10 12:55"]),
        "retired_at": pd.to_datetime(["2026-11-10 13:15", None, None]),
        "season_type": pd.array(["spring_summer", "autumn_winter", None], dtype="string"),
        "season_year": pd.array([2026, 2027, None], dtype="Int64"),
    })


def test_retired_sets_only_retired_of_the_combo():
    old = retired_sets_from_sets(_sets(), *COMBO)
    assert old == [{
        "set_id": "summer", "season_type": "spring_summer", "season_year": 2026,
        "activated_at": datetime(2026, 9, 8, 16, 17), "retired_at": datetime(2026, 11, 10, 13, 15),
    }]


def test_current_set_is_the_active_one():
    cur = current_set_from_sets(_sets(), *COMBO)
    assert cur["set_id"] == "winter"
    assert (cur["season_type"], cur["season_year"], cur["retired_at"]) == ("autumn_winter", 2027, None)


def test_no_retired_sets_and_no_active_set():
    assert retired_sets_from_sets(_sets(), "clothing", "Санкт-Петербург", "ozon") == []
    assert current_set_from_sets(_sets(), "none", "x", "y") is None


def test_final_point_is_grid_point_before_retirement():
    row = _sets().iloc[0]
    grid = lambda t: t.replace(hour=12, minute=37, second=0, microsecond=0)  # noqa: E731
    assert final_point(row, grid) == datetime(2026, 11, 10, 12, 37)
    assert final_point(_sets().iloc[1], grid) is None      # у активного сета вывода нет


class _Inner:
    def get_cards(self, set_id):
        return pd.DataFrame({
            "card_id": ["a", "b", "c"], "sku": [1, 2, 3],
            "status": ["active", "dropped", "active"],
            "created_at": pd.to_datetime(["2026-09-01", "2026-09-01", "2026-11-20"]),
            "dropped_at": pd.to_datetime([None, "2026-11-05", None]),
        })

    def get_strata(self, set_id):
        return "strata:" + set_id


def test_as_of_connector_cuts_cards_to_the_moment():
    conn = AsOfConnector(_Inner(), datetime(2026, 11, 10, 12, 37))
    cards = conn.get_cards("s").set_index("card_id")["status"].to_dict()
    # a - была и осталась; b - выбыла до момента; c - создана позже
    assert cards == {"a": "active", "b": "dropped", "c": "dropped"}
    assert conn.get_strata("s") == "strata:s"             # остальное - как у исходного коннектора
