# ---------- Группы по запросам: пересчёт цен по отметке ядра, история, карточки группы ----------
from contextlib import nullcontext
from datetime import datetime

import pandas as pd
import pytest

from app.config import policies
from app.connectors import schema
from app.query_groups import prices, service
from app.query_groups.models import GroupStatus, QueryGroup, QueryGroupPrice
from app.users.models import UserSubscription

KIDS = {"category": "kids_clothing", "marketplace": "ozon", "geo": "Санкт-Петербург"}
URL = "/api/v1/query_groups"
NOW = datetime(2026, 12, 8, 12, 0)
MARK1 = datetime(2026, 12, 1, 10, 0)
MARK2 = datetime(2026, 12, 8, 10, 0)
RECENT = datetime(2026, 11, 30, 9, 0)          # замер за день до первой отметки


class FakeCore:
    """Состав групп и замеры ядра. cards: group_id -> [(sku, state)], measurements: sku -> [(время, цена)]."""

    def __init__(self):
        self.cards: dict[str, list[tuple[int, str]]] = {}
        self.measurements: dict[int, list[tuple[datetime, float | None]]] = {}
        self.error: Exception | None = None
        self.broken_groups: set[str] = set()

    def get_query_group_cards(self, group_id):
        if self.error is not None or group_id in self.broken_groups:
            raise self.error or RuntimeError("сбой ядра")
        rows = [{"group_id": group_id, "card_id": f"c{sku}", "sku": sku,
                 "name": f"Платье {sku}", "url": f"https://www.ozon.ru/product/{sku}/",
                 "state": state, "added_at": datetime(2026, 11, 1)}
                for sku, state in self.cards.get(group_id, [])]
        return schema.conform(pd.DataFrame(rows, columns=list(schema.QUERY_GROUP_CARDS)),
                              schema.QUERY_GROUP_CARDS)

    def get_measurements(self, skus, date_from=None, date_to=None):
        rows = [{"sku": sku, "parsed_at": at, "card_price": price}
                for sku in skus for at, price in self.measurements.get(sku, [])
                if date_from is None or at >= date_from]
        df = pd.DataFrame(rows, columns=["sku", "parsed_at", "card_price"])
        for col in schema.MEASUREMENTS:
            if col not in df.columns:
                df[col] = None
        return schema.conform(df, schema.MEASUREMENTS)


@pytest.fixture
def core(monkeypatch, db_session):
    fake = FakeCore()
    monkeypatch.setattr(service, "_core_connector", lambda: fake)
    monkeypatch.setattr(prices, "SessionLocal", lambda: nullcontext(db_session))
    return fake


@pytest.fixture
def corp(make_user, db_session):
    user, headers = make_user("corporate")
    db_session.add(UserSubscription(user_id=user.id, **KIDS))
    db_session.commit()
    return user, headers


def _group(db_session, owner, mark=MARK1, status=GroupStatus.SUBMITTED, level4="Школьные",
           started=None):
    group = QueryGroup(owner_id=owner.id, **KIDS, level2="Платья и сарафаны", level3="Платья",
                       level4=level4, search_query=f"{level4} Платья", status=status,
                       core_status="active", cycle_started_at=started, cycle_finished_at=mark)
    db_session.add(group)
    db_session.commit()
    return group


def _fill(core, group, n=30, state="live", start=1, base=100.0):
    """n карточек группы с ценами base+1, base+2, ... (sku идут с start)."""
    skus = range(start, start + n)
    core.cards.setdefault(str(group.id), []).extend((sku, state) for sku in skus)
    for i, sku in enumerate(skus, start=1):
        core.measurements[sku] = [(RECENT, base + i)]


def _rows(db_session, group):
    return (db_session.query(QueryGroupPrice).filter_by(group_id=group.id)
            .order_by(QueryGroupPrice.cycle_finished_at).all())


# ---------- 1. Когда считаем ----------
def test_group_with_cycle_mark_gets_three_prices(db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 30)                          # цены 101..130

    assert prices.recalc_due() == 1

    row, = _rows(db_session, group)
    assert row.n_cards == 30 and row.cycle_finished_at == MARK1
    assert (row.price_p25, row.price_median, row.price_p75) == (108.25, 115.5, 122.75)
    assert row.computed_at is not None


def test_same_mark_is_not_recalculated_new_mark_adds_a_row(db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 30)
    prices.recalc_due()

    assert prices.recalc_due() == 0              # отметка прежняя - ничего не делаем
    assert len(_rows(db_session, group)) == 1

    for sku in range(1, 31):                        # через неделю цены выросли
        core.measurements[sku].append((datetime(2026, 12, 8, 8, 0), 200.0 + sku))
    group.cycle_finished_at = MARK2
    db_session.commit()

    assert prices.recalc_due() == 1
    old, new = _rows(db_session, group)
    assert old.price_median == 115.5                # старый результат не перезаписан
    assert new.cycle_finished_at == MARK2 and new.price_median == 215.5


def test_group_without_cycle_mark_is_not_calculated(db_session, corp, core):
    group = _group(db_session, corp[0], mark=None)
    _fill(core, group, 30)

    assert prices.recalc_due() == 0
    assert _rows(db_session, group) == []


@pytest.mark.parametrize("status", [GroupStatus.PENDING, GroupStatus.REJECTED, GroupStatus.DELETED])
def test_groups_not_accepted_by_core_are_not_calculated(db_session, corp, core, status):
    group = _group(db_session, corp[0], status=status)
    _fill(core, group, 30)

    assert prices.recalc_due() == 0


# ---------- 2. Из чего считаем ----------
def test_only_live_cards_with_recent_price_are_counted(db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 30)                                    # живые, цены 101..130
    _fill(core, group, 5, state="gone", start=100, base=5000.0)   # пропавшие
    core.measurements[1] = [(datetime(2026, 11, 1), 100000.0)]    # замер старше окна
    core.measurements[2] = [(RECENT, None)]                       # цены нет
    core.measurements[3] = [(datetime(2026, 11, 28), 10.0), (RECENT, 103.0)]  # берётся последний

    prices.recalc_due()

    row, = _rows(db_session, group)
    assert row.n_cards == 28                                  # без sku 1 и 2
    assert row.price_p75 < 5000 and row.price_p25 > 10


def test_card_without_fresh_measurement_is_left_out_not_priced_by_old_price(
        db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 30)
    prices.recalc_due()
    for sku in range(1, 31):                      # через неделю замерены все, кроме трёх
        if sku > 3:
            core.measurements[sku].append((datetime(2026, 12, 8, 8, 0), 500.0))
    core.measurements[1][0] = (RECENT, 99999.0)   # прежняя цена этих трёх - не должна попасть в расчёт
    group.cycle_finished_at = MARK2
    db_session.commit()

    prices.recalc_due()

    _, new = _rows(db_session, group)
    assert new.n_cards == 27                      # без sku 1-3: у них нет замера нового цикла
    assert (new.price_p25, new.price_median, new.price_p75) == (500.0, 500.0, 500.0)


def test_round_start_cuts_off_measurements_made_before_the_round(db_session, corp, core):
    group = _group(db_session, corp[0], started=datetime(2026, 11, 29, 4, 0))
    _fill(core, group, 30)                                    # замеры 30 ноября - в раунде
    core.measurements[1] = [(datetime(2026, 11, 28, 20, 0), 7777.0)]    # за 8 часов до раунда
    core.measurements[2] = [(datetime(2026, 11, 29, 4, 0), 202.0)]      # ровно на старте раунда

    prices.recalc_due()

    row, = _rows(db_session, group)
    assert row.n_cards == 29                                  # sku 1 - замер до раунда, не считается
    assert row.price_p75 < 7777


def test_first_cycle_without_round_uses_days_before_the_mark(db_session, corp, core):
    group = _group(db_session, corp[0], started=None)         # mark = 1 декабря, окно с 24 ноября
    _fill(core, group, 30)
    core.measurements[1] = [(datetime(2026, 11, 23, 23, 0), 7777.0)]    # раньше окна
    core.measurements[2] = [(datetime(2026, 11, 24, 10, 0), 202.0)]     # в окне

    prices.recalc_due()

    row, = _rows(db_session, group)
    assert row.n_cards == 29


def test_no_priced_cards_stores_row_without_prices_and_is_not_retried(db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 0)            # нейросеть оставила в группе нечего считать

    assert prices.recalc_due() == 1
    row, = _rows(db_session, group)
    assert row.n_cards == 0
    assert row.price_p25 is None and row.price_median is None and row.price_p75 is None
    assert prices.recalc_due() == 0


def test_few_priced_cards_still_give_prices(db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 3)            # после отбора нейросетью осталось меньше 26 карточек

    assert prices.recalc_due() == 1
    row, = _rows(db_session, group)
    assert row.n_cards == 3
    assert row.price_p25 is not None and row.price_median is not None and row.price_p75 is not None


def test_single_priced_card_gives_equal_prices(db_session, corp, core):
    group = _group(db_session, corp[0])
    _fill(core, group, 1, base=500.0)   # цена 501

    prices.recalc_due()

    row, = _rows(db_session, group)
    assert row.n_cards == 1
    assert row.price_p25 == row.price_median == row.price_p75 == 501.0


def test_failure_of_one_group_does_not_stop_others_and_is_retried(db_session, corp, core):
    broken = _group(db_session, corp[0], level4="Сбойная")
    fine = _group(db_session, corp[0], level4="Рабочая")
    _fill(core, fine, 30)
    core.broken_groups.add(str(broken.id))

    assert prices.recalc_due() == 1
    assert _rows(db_session, broken) == [] and len(_rows(db_session, fine)) == 1

    core.broken_groups.clear()
    _fill(core, broken, 30)
    assert prices.recalc_due() == 1
    assert len(_rows(db_session, broken)) == 1


# ---------- 3. API ----------
def test_table_shows_latest_calculation(client, db_session, corp, core):
    user, headers = corp
    first = _group(db_session, user, level4="Старая")
    second = _group(db_session, user, level4="Новая", mark=None)     # набор ещё не закончен
    _fill(core, first, 30)
    prices.recalc_due()
    first.cycle_finished_at = MARK2
    db_session.commit()
    for sku in range(1, 31):
        core.measurements[sku] = [(datetime(2026, 12, 8, 8, 0), 300.0 + sku)]
    prices.recalc_due()

    rows = {g["level4"]: g for g in client.get(URL, params=KIDS, headers=headers).json()}

    assert rows["Старая"]["price_median"] == 315.5 and rows["Старая"]["priced_cards"] == 30
    assert rows["Старая"]["price_p25"] == 308.25 and rows["Старая"]["price_p75"] == 322.75
    assert rows["Старая"]["calculated_at"] is not None
    assert rows["Новая"]["price_median"] is None and rows["Новая"]["calculated_at"] is None
    assert second.core_status == "active"


def test_history_is_ordered_from_old_to_new(client, db_session, corp, core):
    user, headers = corp
    group = _group(db_session, user)
    _fill(core, group, 30)
    prices.recalc_due()
    for sku in range(1, 31):
        core.measurements[sku].append((datetime(2026, 12, 8, 8, 0), 200.0 + sku))
    group.cycle_finished_at = MARK2
    db_session.commit()
    prices.recalc_due()

    points = client.get(f"{URL}/{group.id}/history", headers=headers).json()

    assert [p["cycle_finished_at"] for p in points] == ["2026-12-01T10:00:00", "2026-12-08T10:00:00"]
    assert points[0]["priced_cards"] == 30 and points[0]["price_median"] == 115.5
    assert points[1]["priced_cards"] == 30 and points[1]["price_median"] == 215.5


def test_cards_of_group_with_last_price(client, db_session, corp, core, monkeypatch):
    user, headers = corp
    group = _group(db_session, user)
    _fill(core, group, 3)
    _fill(core, group, 1, state="gone", start=50)
    core.measurements[2] = [(datetime(2026, 12, 4), 90.0), (datetime(2026, 12, 7), 95.5)]
    core.measurements[3] = []                                  # цены в окне нет
    monkeypatch.setattr(prices, "datetime", type("D", (datetime,), {"now": staticmethod(lambda: NOW)}))

    cards = client.get(f"{URL}/{group.id}/cards", headers=headers).json()

    assert [c["sku"] for c in cards] == ["1", "2", "3"]         # пропавшая карточка не показана
    assert cards[0]["name"] == "Платье 1" and cards[0]["url"] == "https://www.ozon.ru/product/1/"
    assert cards[0]["last_price"] == 101.0
    assert cards[1]["last_price"] == 95.5 and cards[1]["last_price_at"] == "2026-12-07T00:00:00"
    assert cards[2]["last_price"] is None and cards[2]["last_price_at"] is None


def test_cards_when_core_is_down_is_503(client, db_session, corp, core):
    user, headers = corp
    group = _group(db_session, user)
    core.error = RuntimeError("база ядра недоступна")

    assert client.get(f"{URL}/{group.id}/cards", headers=headers).status_code == 503


def test_other_users_group_details_are_404(client, db_session, corp, make_user, core):
    group = _group(db_session, corp[0])
    _, stranger = make_user("corporate")

    assert client.get(f"{URL}/{group.id}/cards", headers=stranger).status_code == 404
    assert client.get(f"{URL}/{group.id}/history", headers=stranger).status_code == 404


def test_details_require_my_assortment(client, make_user):
    _, headers = make_user("saas")

    some_id = "3f1b0a6e-0000-0000-0000-000000000000"
    assert client.get(f"{URL}/{some_id}/history", headers=headers).status_code == 403
    assert client.get(f"{URL}/{some_id}/cards", headers=headers).status_code == 403