# ---------- Админ-эндпоинты: тарифы пользователей и бесплатные подкатегории ----------
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd

from app.config import policies
from app.db import repository as repo

USERS = "/api/v1/access/users"
FREE = "/api/v1/access/free-subcategories"
KIDS = "kids_clothing"
GIRLS_BLOUSES = "Блузы и рубашки, девочки"
BOYS_OUTERWEAR = "Верхняя одежда, мальчики"
BOYS_TSHIRTS = "Футболки, мальчики"


def _calculated(session, level_key, category=KIDS):
    result = SimpleNamespace(
        set_id=str(uuid4()), category=category, level="subcategory", level_key=level_key,
        algorithm="EWMA", n_cards=150, total_quota=205, deficit_share=0.0, scale_factor=1.0,
        sufficient=True, insufficient_reason=None, warning=None,
        events=pd.DataFrame(), curve=pd.DataFrame())
    repo.save_run(session, result, marketplace="ozon", geo="Санкт-Петербург",
                  grid_point_at=pd.Timestamp("2026-11-01 00:37"))
    session.flush()


def _three_calculated(session):
    for key in ("Блузы и рубашки (f, слой 1)", "Верхняя одежда (m, слой 3)",
                "Футболки (m, слой 1)"):
        _calculated(session, key)


# ---------- Кто может ----------
def test_admin_routes_reject_non_admin(client, make_user):
    _, headers = make_user("corporate")

    assert client.get(USERS, headers=headers).status_code == 403
    assert client.get(FREE, params={"category": KIDS}, headers=headers).status_code == 403
    assert client.patch(f"{USERS}/x", json={"tariff": "free"}, headers=headers).status_code == 403


def test_admin_routes_reject_missing_token(client):
    assert client.get(USERS).status_code in (401, 403)


# ---------- Пользователи ----------
def test_list_users_shows_tariff_and_limits(client, make_user):
    _, admin = make_user("corporate", is_admin=True)
    own, _ = make_user("saas", niche_limit=7)
    default, _ = make_user("free")

    rows = {r["username"]: r for r in client.get(USERS, headers=admin).json()}

    assert rows[own.username] == {"username": own.username, "tariff": "saas", "niche_limit": 7,
                                  "niche_limit_effective": 7, "niches_used": 0,
                                  "query_group_limit": None,
                                  "query_group_limit_effective": policies.QUERY_GROUPS_DEFAULT_LIMIT,
                                  "query_groups_used": 0, "is_admin": False}
    assert rows[default.username]["niche_limit"] is None
    assert rows[default.username]["niche_limit_effective"] == policies.NICHES_DEFAULT_LIMIT


def test_patch_changes_tariff_and_limit(client, make_user):
    _, admin = make_user("corporate", is_admin=True)
    target, _ = make_user("free")

    response = client.patch(f"{USERS}/{target.username}",
                            json={"tariff": "corporate", "niche_limit": 5}, headers=admin)

    assert response.status_code == 200
    assert response.json()["tariff"] == "corporate"
    assert response.json()["niche_limit_effective"] == 5


def test_patch_without_field_keeps_it_and_null_resets_limit(client, make_user):
    _, admin = make_user("corporate", is_admin=True)
    target, _ = make_user("saas", niche_limit=5)

    only_tariff = client.patch(f"{USERS}/{target.username}", json={"tariff": "free"},
                               headers=admin).json()
    assert only_tariff["tariff"] == "free" and only_tariff["niche_limit"] == 5

    reset = client.patch(f"{USERS}/{target.username}", json={"niche_limit": None},
                         headers=admin).json()
    assert reset["niche_limit"] is None
    assert reset["niche_limit_effective"] == policies.NICHES_DEFAULT_LIMIT


def test_patch_changes_and_resets_query_group_limit(client, make_user):
    _, admin = make_user("corporate", is_admin=True)
    target, _ = make_user("corporate")

    changed = client.patch(f"{USERS}/{target.username}", json={"query_group_limit": 80},
                           headers=admin).json()
    assert changed["query_group_limit"] == 80 and changed["query_group_limit_effective"] == 80
    assert changed["niche_limit"] is None              # другие поля не тронуты

    reset = client.patch(f"{USERS}/{target.username}", json={"query_group_limit": None},
                         headers=admin).json()
    assert reset["query_group_limit"] is None
    assert reset["query_group_limit_effective"] == policies.QUERY_GROUPS_DEFAULT_LIMIT


def test_patch_rejects_negative_query_group_limit(client, make_user):
    _, admin = make_user("corporate", is_admin=True)
    target, _ = make_user("corporate")

    response = client.patch(f"{USERS}/{target.username}", json={"query_group_limit": -1},
                            headers=admin)

    assert response.status_code == 422


def test_patch_rejects_unknown_tariff(client, make_user):
    _, admin = make_user("corporate", is_admin=True)
    target, _ = make_user("free")

    response = client.patch(f"{USERS}/{target.username}", json={"tariff": "vip"}, headers=admin)

    assert response.status_code == 400


def test_patch_unknown_user_is_404(client, make_user):
    _, admin = make_user("corporate", is_admin=True)

    assert client.patch(f"{USERS}/no-such-user", json={"tariff": "free"},
                        headers=admin).status_code == 404


# ---------- Бесплатные подкатегории ----------
def test_put_free_subcategories_and_read_back(client, db_session, make_user, monkeypatch):
    monkeypatch.setattr(policies, "FREE_SUBCATEGORIES_PER_CATEGORY", 2)
    _three_calculated(db_session)
    _, admin = make_user("corporate", is_admin=True)

    put = client.put(FREE, json={"category": KIDS,
                                 "subcategories": [GIRLS_BLOUSES, BOYS_OUTERWEAR]}, headers=admin)

    assert put.status_code == 200
    body = client.get(FREE, params={"category": KIDS}, headers=admin).json()
    assert body["chosen"] == sorted([GIRLS_BLOUSES, BOYS_OUTERWEAR])
    assert body["limit"] == 2
    assert set(body["available"]) == {GIRLS_BLOUSES, BOYS_OUTERWEAR, BOYS_TSHIRTS}


def test_put_replaces_previous_choice(client, db_session, make_user, monkeypatch):
    monkeypatch.setattr(policies, "FREE_SUBCATEGORIES_PER_CATEGORY", 2)
    _three_calculated(db_session)
    _, admin = make_user("corporate", is_admin=True)
    client.put(FREE, json={"category": KIDS, "subcategories": [GIRLS_BLOUSES]}, headers=admin)

    client.put(FREE, json={"category": KIDS, "subcategories": [BOYS_TSHIRTS]}, headers=admin)

    assert client.get(FREE, params={"category": KIDS}, headers=admin).json()["chosen"] == [BOYS_TSHIRTS]


def test_put_rejects_more_than_limit(client, db_session, make_user, monkeypatch):
    monkeypatch.setattr(policies, "FREE_SUBCATEGORIES_PER_CATEGORY", 2)
    _three_calculated(db_session)
    _, admin = make_user("corporate", is_admin=True)

    response = client.put(FREE, json={"category": KIDS, "subcategories": [
        GIRLS_BLOUSES, BOYS_OUTERWEAR, BOYS_TSHIRTS]}, headers=admin)

    assert response.status_code == 400


def test_put_rejects_subcategory_without_calculations(client, db_session, make_user):
    _calculated(db_session, "Футболки (m, слой 1)")
    _, admin = make_user("corporate", is_admin=True)

    response = client.put(FREE, json={"category": KIDS, "subcategories": ["Плащи, девочки"]},
                          headers=admin)

    assert response.status_code == 400
    assert "Плащи, девочки" in response.json()["detail"]