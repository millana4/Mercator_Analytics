# ---------- MockConnector: группы по запросам из pg-дампа ----------
import pandas as pd

from app.connectors import schema
from tests.unit.test_mock_connector_niches import (CARD_COLUMNS, CARD_ROWS, TS, _base_tables,
                                                   _connector, _copy)

CORE_G = "20000000-0000-0000-0000-00000000000a"
CORE_H = "20000000-0000-0000-0000-00000000000b"
EXT_G = "f0000000-0000-0000-0000-00000000000a"
EXT_H = "f0000000-0000-0000-0000-00000000000b"
STARTED = "2026-12-06 04:00:00+03"
FINISHED = "2026-12-07 10:30:00+03"


def _group_tables() -> list[str]:
    return [
        _copy("query_group", ["id", "marketplace_id", "category_id", "geo_id", "external_id",
                              "search_query", "status", "error", "cycle_started_at",
                              "cycle_finished_at"],
              [(CORE_G, 1, 2, 1, EXT_G, "Школьные Платья", "active", None, STARTED, FINISHED),
               (CORE_H, 1, 2, 1, EXT_H, "Редкие Платья", "failed", "новых карточек нет",
                None, None)]),
        _copy("query_group_card", ["id", "group_id", "card_id", "state", "added_at"],
              [("m1", CORE_G, "c1", "live", TS), ("m2", CORE_G, "c2", "gone", TS),
               ("m3", CORE_H, "c3", "live", TS)]),
    ]


def _new_dump(tmp_path):
    return _connector(tmp_path, _base_tables(CARD_COLUMNS, CARD_ROWS) + _group_tables())


def test_get_query_groups(tmp_path):
    groups = _new_dump(tmp_path).get_query_groups()

    assert list(groups.columns) == list(schema.QUERY_GROUPS)
    by_id = groups.set_index("group_id")
    assert set(by_id.index) == {EXT_G, EXT_H}
    g = by_id.loc[EXT_G]
    assert (g["marketplace"], g["category"], g["geo"]) == ("ozon", "kids_clothing",
                                                           "Санкт-Петербург")
    assert g["status"] == "active" and pd.isna(g["error"])
    assert g["cycle_started_at"] == pd.Timestamp("2026-12-06 04:00:00")
    assert g["cycle_finished_at"] == pd.Timestamp("2026-12-07 10:30:00")
    h = by_id.loc[EXT_H]
    assert h["error"] == "новых карточек нет"
    assert pd.isna(h["cycle_started_at"]) and pd.isna(h["cycle_finished_at"])


def test_get_query_group_cards_has_live_and_gone_of_that_group_only(tmp_path):
    cards = _new_dump(tmp_path).get_query_group_cards(EXT_G)

    assert list(cards.columns) == list(schema.QUERY_GROUP_CARDS)
    by_id = cards.set_index("card_id")
    assert set(by_id.index) == {"c1", "c2"}                 # c3 - в другой группе
    assert (by_id["group_id"] == EXT_G).all()
    assert by_id.loc["c1", "state"] == "live" and by_id.loc["c2", "state"] == "gone"
    assert by_id.loc["c1", "sku"] == 101 and by_id.loc["c1", "name"] == "Карточка страты"


def test_unknown_group_has_no_cards(tmp_path):
    cards = _new_dump(tmp_path).get_query_group_cards("ffffffff-0000-0000-0000-000000000000")

    assert cards.empty and list(cards.columns) == list(schema.QUERY_GROUP_CARDS)


def test_old_dump_without_group_tables(tmp_path):
    conn = _connector(tmp_path, _base_tables(CARD_COLUMNS, CARD_ROWS))

    groups = conn.get_query_groups()
    cards = conn.get_query_group_cards(EXT_G)

    assert groups.empty and list(groups.columns) == list(schema.QUERY_GROUPS)
    assert cards.empty and list(cards.columns) == list(schema.QUERY_GROUP_CARDS)