# ---------- Группы по запросам: загрузка таблицы, лимит, ядро, удаление, синхронизация ----------
from contextlib import nullcontext
from datetime import datetime

import pandas as pd
import pytest

from app.config import policies
from app.connectors import schema
from app.core_api.client import CoreRejected, CoreUnavailable
from app.query_groups import service
from app.query_groups.models import GroupStatus, QueryGroup
from app.users.models import UserSubscription

KIDS = {"category": "kids_clothing", "marketplace": "ozon", "geo": "Санкт-Петербург"}
URL = "/api/v1/query_groups"
HEADER = "2 уровень УТ;3 уровень УТ;4 уровень УТ"


def _csv(*lines: str, header: str = HEADER) -> bytes:
    return "\n".join([header, *lines]).encode("utf-8")


class FakeCoreClient:
    """Ядро, которое принимает создание и удаление групп; можно включить отказ."""

    def __init__(self):
        self.created, self.deleted = [], []
        self.create_error: Exception | None = None
        self.delete_error: Exception | None = None

    def create_query_group(self, group):
        if self.create_error is not None:
            raise self.create_error
        self.created.append((group.id, group.search_query))

    def delete_query_group(self, external_id):
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted.append(external_id)


class FakeCoreConnector:
    def __init__(self, rows=None, error: Exception | None = None):
        self.rows = rows or []
        self.error = error

    def get_query_groups(self) -> pd.DataFrame:
        if self.error is not None:
            raise self.error
        return schema.conform(pd.DataFrame(self.rows, columns=list(schema.QUERY_GROUPS)),
                              schema.QUERY_GROUPS)


@pytest.fixture
def core(monkeypatch):
    fake = FakeCoreClient()
    monkeypatch.setattr(service, "get_core_client", lambda: fake)
    return fake


@pytest.fixture
def same_session(monkeypatch, db_session):
    """Фоновые функции открывают SessionLocal(): в тесте это та же db_session."""
    monkeypatch.setattr(service, "SessionLocal", lambda: nullcontext(db_session))


@pytest.fixture
def corp(make_user, db_session):
    """Корпоративный пользователь с подпиской на детскую одежду: (пользователь, заголовок входа)."""
    user, headers = make_user("corporate")
    db_session.add(UserSubscription(user_id=user.id, **KIDS))
    db_session.commit()          # сервис при отказе делает rollback: пользователь должен быть сохранён
    return user, headers


def _upload(client, headers, raw: bytes, **params):
    return client.post(URL + "/upload", params={**KIDS, **params}, content=raw,
                       headers={**headers, "Content-Type": "text/csv"})


def _group(db_session, owner, level4="Школьные", status=GroupStatus.SUBMITTED, **fields):
    group = QueryGroup(owner_id=owner.id, **{**KIDS, **fields}, level2="Платья и сарафаны",
                       level3="Платья", level4=level4, search_query=f"{level4} Платья",
                       status=status)
    db_session.add(group)
    db_session.flush()
    return group


# ---------- 1. Доступ ----------
def test_routes_require_auth(client):
    assert client.get(URL).status_code in (401, 403)
    assert client.get(URL + "/template").status_code in (401, 403)


@pytest.mark.parametrize("tariff", ["free", "saas"])
def test_tariff_without_my_assortment_is_forbidden(client, make_user, tariff):
    _, headers = make_user(tariff)
    assert client.get(URL, headers=headers).status_code == 403
    assert client.get(URL + "/limits", headers=headers).status_code == 403
    assert _upload(client, headers, _csv("А;Б;В")).status_code == 403


def test_template_is_downloadable_and_loads_back(client, corp, core):
    _, headers = corp
    response = client.get(URL + "/template", headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    uploaded = _upload(client, headers, response.content)
    assert uploaded.status_code == 201 and uploaded.json()["added"] == 1


# ---------- 2. Загрузка CSV ----------
def test_upload_creates_groups_and_sends_them_to_core(client, corp, core):
    _, headers = corp
    response = _upload(client, headers, _csv("Платья и сарафаны;Платья;Школьные",
                                             "Платья и сарафаны;Платья;Платья нарядные"))

    assert response.status_code == 201
    assert response.json() == {"added": 2, "duplicates": 0, "used": 2,
                               "limit": policies.QUERY_GROUPS_DEFAULT_LIMIT}
    assert sorted(q for _, q in core.created) == ["Платья нарядные", "Школьные Платья"]

    groups = client.get(URL, params=KIDS, headers=headers).json()
    assert {g["search_query"] for g in groups} == {"Платья нарядные", "Школьные Платья"}
    assert {g["status"] for g in groups} == {"submitted"}
    assert groups[0]["core_status"] is None and groups[0]["cycle_finished_at"] is None


def test_duplicates_in_file_and_in_existing_groups_are_skipped(client, corp, core):
    _, headers = corp
    _upload(client, headers, _csv("А;Б;В"))

    response = _upload(client, headers, _csv("а;б;в", "А;Б;Г", "А;Б;Г"))

    assert response.json()["added"] == 1 and response.json()["duplicates"] == 2
    assert len(client.get(URL, headers=headers).json()) == 2
    assert len(core.created) == 2


def test_same_row_in_other_bundle_is_not_a_duplicate(client, corp, core, db_session):
    user, headers = corp
    db_session.add(UserSubscription(user_id=user.id, category="clothing", marketplace="ozon",
                                    geo="Санкт-Петербург"))
    db_session.commit()
    _upload(client, headers, _csv("А;Б;В"))

    response = _upload(client, headers, _csv("А;Б;В"), category="clothing")

    assert response.json()["added"] == 1


def test_bad_table_saves_nothing(client, corp, core):
    _, headers = corp
    response = _upload(client, headers, _csv("А;Б;В", "А;;В"))

    assert response.status_code == 400
    assert "Строка 3: не заполнено «3 уровень УТ»" in response.json()["detail"]
    assert client.get(URL, headers=headers).json() == []
    assert core.created == []


def test_wrong_template_is_400(client, corp, core):
    _, headers = corp
    response = _upload(client, headers, b"a;b;c\n1;2;3\n")

    assert response.status_code == 400 and "не по шаблону" in response.json()["detail"]


def test_too_big_file_is_413(client, corp, core, monkeypatch):
    _, headers = corp
    monkeypatch.setattr(policies, "QUERY_GROUP_MAX_CSV_BYTES", 10)

    assert _upload(client, headers, _csv("А;Б;В")).status_code == 413


def test_bundle_must_be_subscribed(client, corp, core):
    _, headers = corp
    response = _upload(client, headers, _csv("А;Б;В"), category="clothing")

    assert response.status_code == 400 and "недоступна" in response.json()["detail"]


# ---------- 3. Ручной ввод ----------
def test_manual_rows(client, corp, core):
    _, headers = corp
    body = {**KIDS, "rows": [{"level2": "Платья и сарафаны", "level3": "Платья",
                              "level4": "Школьные"},
                             {"level2": "Платья и сарафаны", "level3": "Платья",
                              "level4": "школьные"}]}

    response = client.post(URL + "/rows", json=body, headers=headers)

    assert response.status_code == 201
    assert response.json()["added"] == 1 and response.json()["duplicates"] == 1


def test_manual_row_with_empty_cell_is_400(client, corp, core):
    _, headers = corp
    body = {**KIDS, "rows": [{"level2": "А", "level3": " ", "level4": "В"}]}

    response = client.post(URL + "/rows", json=body, headers=headers)

    assert response.status_code == 400
    assert "Строка 1: не заполнено «3 уровень УТ»" in response.json()["detail"]


# ---------- 4. Лимит ----------
def test_default_limit_comes_from_policies(client, corp, core, monkeypatch):
    monkeypatch.setattr(policies, "QUERY_GROUPS_DEFAULT_LIMIT", 2)
    _, headers = corp

    response = _upload(client, headers, _csv("А;Б;В", "А;Б;Г", "А;Б;Д"))

    assert response.status_code == 403
    assert "0 из 2" in response.json()["detail"] and "новых групп: 3" in response.json()["detail"]
    assert client.get(URL, headers=headers).json() == []        # не добавлено ничего
    assert core.created == []
    assert _upload(client, headers, _csv("А;Б;В", "А;Б;Г")).status_code == 201
    assert client.get(URL + "/limits", headers=headers).json() == {
        "used": 2, "limit": 2, "tariff": "corporate"}


def test_personal_limit_overrides_default(client, make_user, db_session, core):
    user, headers = make_user("corporate", query_group_limit=1)
    db_session.add(UserSubscription(user_id=user.id, **KIDS))
    db_session.commit()

    assert _upload(client, headers, _csv("А;Б;В", "А;Б;Г")).status_code == 403
    assert _upload(client, headers, _csv("А;Б;В")).status_code == 201


def test_deleted_and_rejected_groups_do_not_take_limit(db_session, corp):
    user, _ = corp
    _group(db_session, user, level4="Живая")
    _group(db_session, user, level4="Удалённая", status=GroupStatus.DELETED)
    _group(db_session, user, level4="Отклонённая", status=GroupStatus.REJECTED)

    assert service.active_count(db_session, user.id) == 1


# ---------- 5. Ядро ----------
def test_core_unavailable_keeps_groups_pending_and_resend_sends_them(
        client, corp, core, same_session, db_session, monkeypatch):
    _, headers = corp
    core.create_error = CoreUnavailable("нет связи")

    response = _upload(client, headers, _csv("А;Б;В", "А;Б;Г"))

    assert response.status_code == 201 and response.json()["added"] == 2
    groups = db_session.query(QueryGroup).all()
    assert {g.status for g in groups} == {GroupStatus.PENDING}
    assert any(g.submit_error == "нет связи" for g in groups)
    assert core.created == []

    core.create_error = None
    monkeypatch.setattr(service, "_core_connector", lambda: FakeCoreConnector())
    service.resend_to_core()
    db_session.expire_all()
    assert {g.status for g in db_session.query(QueryGroup).all()} == {GroupStatus.SUBMITTED}
    assert len(core.created) == 2
    assert all(g.submit_error is None for g in db_session.query(QueryGroup).all())


def test_core_rejection_marks_group_and_frees_the_row(client, corp, core, db_session):
    _, headers = corp
    core.create_error = CoreRejected("запрос слишком короткий")

    response = _upload(client, headers, _csv("А;Б;В"))

    assert response.status_code == 201
    group = db_session.query(QueryGroup).one()
    assert group.status == GroupStatus.REJECTED
    assert "запрос слишком короткий" in group.submit_error
    assert client.get(URL + "/limits", headers=headers).json()["used"] == 0

    core.create_error = None
    assert _upload(client, headers, _csv("А;Б;В")).json()["added"] == 1   # строку можно подать снова


# ---------- 6. Удаление и чужие группы ----------
def test_delete_marks_group_and_tells_core(client, corp, core, db_session):
    user, headers = corp
    group = _group(db_session, user)

    response = client.delete(f"{URL}/{group.id}", headers=headers)

    assert response.status_code == 200 and response.json()["status"] == "deleted"
    db_session.refresh(group)
    assert group.status == GroupStatus.DELETED and group.deleted_at is not None
    assert core.deleted == [group.id]
    assert client.get(URL, headers=headers).json() == []
    assert client.delete(f"{URL}/{group.id}", headers=headers).status_code == 404


def test_deleted_row_can_be_added_again(client, corp, core, db_session):
    _, headers = corp
    _upload(client, headers, _csv("А;Б;В"))
    group_id = client.get(URL, headers=headers).json()[0]["id"]
    client.delete(f"{URL}/{group_id}", headers=headers)

    assert _upload(client, headers, _csv("А;Б;В")).json()["added"] == 1


def test_delete_when_core_unavailable_is_resent(client, corp, core, same_session, db_session,
                                                monkeypatch):
    user, headers = corp
    group = _group(db_session, user)
    core.delete_error = CoreUnavailable("нет связи")

    assert client.delete(f"{URL}/{group.id}", headers=headers).status_code == 200
    db_session.refresh(group)
    assert group.status == GroupStatus.DELETED and "не отправлено" in group.submit_error

    core.delete_error = None
    monkeypatch.setattr(service, "_core_connector", lambda: FakeCoreConnector())
    service.resend_to_core()
    db_session.refresh(group)
    assert group.submit_error is None and core.deleted == [group.id]


def test_deleting_rejected_group_does_not_call_core(client, corp, core, db_session):
    user, headers = corp
    group = _group(db_session, user, status=GroupStatus.REJECTED)

    assert client.delete(f"{URL}/{group.id}", headers=headers).status_code == 200
    assert core.deleted == []


def test_groups_are_private(client, corp, make_user, db_session, core):
    owner, _ = corp
    group = _group(db_session, owner)
    stranger, stranger_headers = make_user("corporate")

    assert client.get(URL, headers=stranger_headers).json() == []
    assert client.delete(f"{URL}/{group.id}", headers=stranger_headers).status_code == 404
    db_session.refresh(group)
    assert group.status == GroupStatus.SUBMITTED and core.deleted == []


# ---------- 7. Состояние из ядра ----------
def _core_row(group, status, error=None, cycle_finished_at=None, cycle_started_at=None) -> dict:
    return {"group_id": str(group.id), "marketplace": group.marketplace,
            "category": group.category, "geo": group.geo, "status": status, "error": error,
            "cycle_started_at": cycle_started_at, "cycle_finished_at": cycle_finished_at}


def test_sync_copies_status_error_and_cycle_mark(db_session, corp, same_session, monkeypatch):
    user, _ = corp
    done = _group(db_session, user, level4="Готовая")
    failed = _group(db_session, user, level4="Сбойная")
    pending = _group(db_session, user, level4="Не отправлена", status=GroupStatus.PENDING)
    monkeypatch.setattr(service, "_core_connector", lambda: FakeCoreConnector([
        _core_row(done, "active", None, "2026-12-07 10:30:00", "2026-12-06 04:00:00"),
        _core_row(failed, "failed", "новых карточек нет"),
        _core_row(pending, "new")]))

    assert service.sync_core_state() == 2            # pending ядро ещё не принимало
    assert service.sync_core_state() == 0            # ничего не изменилось
    db_session.expire_all()
    assert done.core_status == "active" and done.cycle_finished_at == datetime(2026, 12, 7, 10, 30)
    assert done.cycle_started_at == datetime(2026, 12, 6, 4, 0)
    assert failed.core_status == "failed" and failed.core_error == "новых карточек нет"
    assert failed.cycle_finished_at is None and failed.cycle_started_at is None
    assert pending.core_status is None


def test_cycle_mark_moves_forward_on_next_sync(db_session, corp, same_session, monkeypatch):
    user, _ = corp
    group = _group(db_session, user)
    monkeypatch.setattr(service, "_core_connector", lambda: FakeCoreConnector([
        _core_row(group, "active", None, "2026-12-07 10:30:00")]))
    service.sync_core_state()
    monkeypatch.setattr(service, "_core_connector", lambda: FakeCoreConnector([
        _core_row(group, "active", None, "2026-12-14 11:00:00")]))

    assert service.sync_core_state() == 1
    db_session.expire_all()
    assert group.cycle_finished_at == datetime(2026, 12, 14, 11, 0)


def test_resend_survives_core_db_failure(db_session, corp, core, same_session, monkeypatch):
    user, _ = corp
    group = _group(db_session, user, status=GroupStatus.PENDING)
    monkeypatch.setattr(service, "_core_connector",
                        lambda: FakeCoreConnector(error=RuntimeError("база ядра недоступна")))

    service.resend_to_core()                         # не падает

    db_session.expire_all()
    assert group.status == GroupStatus.SUBMITTED and group.core_status is None