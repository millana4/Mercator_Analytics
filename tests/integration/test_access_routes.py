# ---------- Доступ к маршрутам аналитики: токен и тариф ----------
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest

from app.analytics import active_sets
from app.config import policies
from app.db import repository as repo
from app.niches.models import Niche, NicheStatus, UserNiche
from app.users.models import FreeSubcategory

KIDS = {"marketplace": "ozon", "category": "kids_clothing", "geo": "Санкт-Петербург"}
GIRLS = "Блузы и рубашки (f, слой 1)"            # название в расчётах
BOYS_TSHIRTS = "Футболки (m, слой 1)"
SNAPSHOT = "/api/v1/snapshot"

URLS = [
    ("/api/v1/catalog", {}),
    ("/api/v1/levels", KIDS),
    (SNAPSHOT, {**KIDS, "level_key": "x", "algorithm": "EWMA"}),
    ("/api/v1/chart.png", {**KIDS, "level_key": "x", "algorithm": "EWMA"}),
    (f"/api/v1/events/{uuid4()}/participants", {}),
    ("/api/v1/cards/1/measurements", {}),
    ("/api/v1/search-dynamics", KIDS),
    ("/api/v1/prod_specs/strata", KIDS),
    (f"/api/v1/prod_specs/strata/{uuid4()}", {}),
]


def _result(set_id, level, level_key):
    return SimpleNamespace(
        set_id=set_id, category="kids_clothing", level=level, level_key=level_key,
        algorithm="EWMA", n_cards=150, total_quota=205, deficit_share=0.0, scale_factor=1.0,
        sufficient=True, insufficient_reason=None, warning=None,
        events=pd.DataFrame(), curve=pd.DataFrame())


def _save(session, result):
    repo.save_run(session, result, marketplace=KIDS["marketplace"], geo=KIDS["geo"],
                  grid_point_at=pd.Timestamp("2026-11-01 00:37"))
    session.flush()


def _niche(session, owner) -> Niche:
    niche = Niche(owner_id=owner.id, category=KIDS["category"], marketplace=KIDS["marketplace"],
                  geo=KIDS["geo"], description="тест",
                  reference_url="https://www.ozon.ru/product/x-1/", status=NicheStatus.SUBMITTED)
    session.add(niche)
    session.flush()
    session.add(UserNiche(user_id=owner.id, niche_id=niche.id))
    session.flush()
    return niche


@pytest.fixture
def calculated(db_session, monkeypatch):
    """Две посчитанные подкатегории; бесплатной выбрана только первая."""
    set_id = str(uuid4())
    monkeypatch.setattr(active_sets, "active_set_ids", lambda *a: [set_id])
    monkeypatch.setattr(policies, "NICHE_VISIBILITY", "own")
    for key in (GIRLS, BOYS_TSHIRTS):
        _save(db_session, _result(set_id, "subcategory", key))
    db_session.add(FreeSubcategory(category=KIDS["category"],
                                   subcategory="Блузы и рубашки, девочки"))
    db_session.flush()
    return set_id


@pytest.mark.parametrize("url,params", URLS)
def test_routes_require_token(client, url, params):
    assert client.get(url, params=params).status_code in (401, 403)


def test_levels_free_user_sees_only_chosen_subcategory(client, make_user, calculated):
    _, headers = make_user("free")

    rows = client.get("/api/v1/levels", params={**KIDS, "level": "subcategory"},
                      headers=headers).json()

    assert {r["level_key"] for r in rows} == {GIRLS}


def test_levels_saas_user_sees_all_subcategories(client, make_user, calculated):
    _, headers = make_user("saas")

    rows = client.get("/api/v1/levels", params={**KIDS, "level": "subcategory"},
                      headers=headers).json()

    assert {r["level_key"] for r in rows} == {GIRLS, BOYS_TSHIRTS}


def test_snapshot_and_chart_of_unchosen_subcategory_are_forbidden_for_free(
        client, make_user, calculated):
    _, headers = make_user("free")
    base = {**KIDS, "level": "subcategory", "algorithm": "EWMA"}

    assert client.get(SNAPSHOT, params={**base, "level_key": GIRLS},
                      headers=headers).status_code == 200
    assert client.get(SNAPSHOT, params={**base, "level_key": BOYS_TSHIRTS},
                      headers=headers).status_code == 403
    assert client.get("/api/v1/chart.png", params={**base, "level_key": BOYS_TSHIRTS},
                      headers=headers).status_code == 403


def test_levels_category_is_hidden_for_free(client, make_user, calculated, db_session):
    _save(db_session, _result(calculated, "category", KIDS["category"]))
    _, headers = make_user("free")

    rows = client.get("/api/v1/levels", params={**KIDS, "level": "category"},
                      headers=headers).json()

    assert rows == []


@pytest.mark.parametrize("tariff", ["saas", "corporate"])
def test_levels_category_is_open_for_paid_tariffs(client, make_user, calculated, db_session,
                                                  tariff):
    _save(db_session, _result(calculated, "category", KIDS["category"]))
    _, headers = make_user(tariff)

    rows = client.get("/api/v1/levels", params={**KIDS, "level": "category"},
                      headers=headers).json()

    assert {r["level_key"] for r in rows} == {KIDS["category"]}


def test_category_snapshot_chart_and_previous_are_forbidden_for_free(
        client, make_user, calculated, db_session):
    _save(db_session, _result(calculated, "category", KIDS["category"]))
    _, headers = make_user("free")
    params = {**KIDS, "level": "category", "level_key": KIDS["category"], "algorithm": "EWMA"}

    assert client.get(SNAPSHOT, params=params, headers=headers).status_code == 403
    assert client.get(SNAPSHOT + "/previous", params=params, headers=headers).status_code == 403
    assert client.get("/api/v1/chart.png", params=params, headers=headers).status_code == 403


def test_category_snapshot_is_open_for_saas(client, make_user, calculated, db_session):
    _save(db_session, _result(calculated, "category", KIDS["category"]))
    _, headers = make_user("saas")
    params = {**KIDS, "level": "category", "level_key": KIDS["category"], "algorithm": "EWMA"}

    assert client.get(SNAPSHOT, params=params, headers=headers).status_code == 200


@pytest.mark.parametrize("tariff", ["free", "saas"])
def test_niche_level_is_closed_without_my_assortment(client, db_session, make_user,
                                                     calculated, tariff):
    user, headers = make_user(tariff)
    niche = _niche(db_session, user)                     # даже своя ниша недоступна

    response = client.get(SNAPSHOT, params={**KIDS, "level": "niche", "level_key": str(niche.id),
                                            "algorithm": "EWMA"}, headers=headers)

    assert response.status_code == 403


def test_niche_level_of_other_user_is_not_found(client, db_session, make_user, calculated):
    owner, _ = make_user("corporate")
    niche = _niche(db_session, owner)
    _, headers = make_user("corporate")

    response = client.get(SNAPSHOT, params={**KIDS, "level": "niche", "level_key": str(niche.id),
                                            "algorithm": "EWMA"}, headers=headers)

    assert response.status_code == 404


def test_niche_level_of_own_niche_is_open_for_corporate(client, db_session, make_user, calculated):
    owner, headers = make_user("corporate")
    niche = _niche(db_session, owner)
    _save(db_session, _result(str(niche.id), "niche", str(niche.id)))

    response = client.get(SNAPSHOT, params={**KIDS, "level": "niche", "level_key": str(niche.id),
                                            "algorithm": "EWMA"}, headers=headers)

    assert response.status_code == 200