# ---------- Группы по запросам: лимит, создание, удаление, досылка в ядро ----------
import logging
from datetime import datetime
from functools import lru_cache
from uuid import UUID

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.access import tariffs
from app.config import policies
from app.connectors.factory import get_connector
from app.core_api.client import CoreRejected, CoreUnavailable, get_core_client
from app.db.session import SessionLocal
from app.query_groups import parsing
from app.query_groups.models import ACTIVE_STATUSES, GroupStatus, QueryGroup
from app.users.models import User, UserSubscription

log = logging.getLogger(__name__)


class GroupError(Exception):
    """Ошибка для пользователя: HTTP-код и текст."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ---------- 1. Лимит ----------
def group_limit(user: User) -> int:
    """Лимит групп пользователя: заданный администратором, иначе общий по умолчанию."""
    if user.query_group_limit is not None:
        return user.query_group_limit
    return policies.QUERY_GROUPS_DEFAULT_LIMIT


def active_count(session: Session, user_id: UUID) -> int:
    """Сколько групп занимает лимит (отклонённые ядром и удалённые не считаются)."""
    return session.scalar(
        select(func.count()).select_from(QueryGroup)
        .where(QueryGroup.owner_id == user_id, QueryGroup.status.in_(ACTIVE_STATUSES)))


def limits(session: Session, user: User) -> dict:
    return {"used": active_count(session, user.id), "limit": group_limit(user),
            "tariff": user.tariff}


# ---------- 2. Чтение ----------
def list_own(session: Session, user: User, category: str | None = None,
             marketplace: str | None = None, geo: str | None = None) -> list[QueryGroup]:
    """Свои группы (чужие не видны никому), кроме удалённых."""
    q = select(QueryGroup).where(QueryGroup.owner_id == user.id,
                                 QueryGroup.status != GroupStatus.DELETED)
    if category:
        q = q.where(QueryGroup.category == category)
    if marketplace:
        q = q.where(QueryGroup.marketplace == marketplace)
    if geo:
        q = q.where(QueryGroup.geo == geo)
    return list(session.scalars(q.order_by(QueryGroup.created_at, QueryGroup.level2,
                                           QueryGroup.level3, QueryGroup.level4)))


def get_own(session: Session, user: User, group_id: UUID) -> QueryGroup:
    """Своя неудалённая группа; чужая или удалённая - 404."""
    group = session.get(QueryGroup, group_id)
    if group is None or group.owner_id != user.id or group.status == GroupStatus.DELETED:
        raise GroupError(404, "Группа не найдена")
    return group


# ---------- 3. Создание ----------
def add_from_csv(session: Session, user: User, category: str, marketplace: str, geo: str,
                 raw: bytes) -> dict:
    """Загрузка таблицы из CSV-файла."""
    try:
        rows = parsing.parse_csv(raw)
    except parsing.TableError as e:
        raise GroupError(400, f"Таблица не принята:\n{e}")
    return _add(session, user, category, marketplace, geo, rows)


def add_from_rows(session: Session, user: User, category: str, marketplace: str, geo: str,
                  raw_rows: list[tuple[str, str, str]]) -> dict:
    """Ручной ввод строк таблицы."""
    try:
        rows = parsing.clean_rows(raw_rows)
    except parsing.TableError as e:
        raise GroupError(400, f"Таблица не принята:\n{e}")
    return _add(session, user, category, marketplace, geo, rows)


def _add(session: Session, user: User, category: str, marketplace: str, geo: str,
         rows: list[parsing.Row]) -> dict:
    """Сохранить новые группы и отправить их в ядро. Повторы (в таблице и среди уже
    имеющихся групп связки) пропускаются. Не помещаются в лимит - не добавляется ничего.
    Если ядро недоступно, группы остаются pending и досылаются планировщиком."""
    if not tariffs.has_feature(user.tariff, tariffs.MY_ASSORTMENT):
        raise GroupError(403, "«Мой ассортимент» недоступен на вашем тарифе")
    subscribed = session.scalar(
        select(UserSubscription.id).where(
            UserSubscription.user_id == user.id,
            UserSubscription.category == category,
            UserSubscription.marketplace == marketplace,
            UserSubscription.geo == geo))
    if subscribed is None:
        raise GroupError(400, "Связка категория / маркетплейс / гео недоступна пользователю")

    unique, _ = parsing.dedupe(rows)

    # Лимит - под блокировкой строки пользователя: два одновременных запроса не обойдут его.
    session.execute(select(User.id).where(User.id == user.id).with_for_update())
    existing = {
        parsing.row_key((l2, l3, l4)) for l2, l3, l4 in session.execute(
            select(QueryGroup.level2, QueryGroup.level3, QueryGroup.level4).where(
                QueryGroup.owner_id == user.id, QueryGroup.category == category,
                QueryGroup.marketplace == marketplace, QueryGroup.geo == geo,
                QueryGroup.status.in_(ACTIVE_STATUSES)))}
    new = [r for r in unique if parsing.row_key(r) not in existing]
    duplicates = len(rows) - len(new)

    used = active_count(session, user.id)
    limit = group_limit(user)
    if not new:
        session.rollback()
        return {"added": 0, "duplicates": duplicates, "used": used, "limit": limit}
    if used + len(new) > limit:
        session.rollback()
        raise GroupError(
            403, f"Лимит групп: {used} из {limit}. В таблице новых групп: {len(new)}, "
                 f"можно добавить ещё {max(limit - used, 0)}. Удалите лишние группы или "
                 f"уменьшите таблицу.")

    groups = [QueryGroup(owner_id=user.id, category=category, marketplace=marketplace, geo=geo,
                         level2=l2, level3=l3, level4=l4,
                         search_query=parsing.build_query(l3, l4), status=GroupStatus.PENDING)
              for l2, l3, l4 in new]
    session.add_all(groups)
    session.commit()

    client = get_core_client()
    for group in groups:
        if not _submit(session, client, group):
            break          # ядро недоступно: остальные досылает планировщик
    log.info("Пользователь %s добавил групп: %d (повторов пропущено %d)",
             user.username, len(groups), duplicates)
    return {"added": len(groups), "duplicates": duplicates,
            "used": active_count(session, user.id), "limit": limit}


def _submit(session: Session, client, group: QueryGroup) -> bool:
    """Отправить группу в ядро. False - ядро недоступно, дальше слать бессмысленно."""
    try:
        client.create_query_group(group)
    except CoreRejected as e:
        group.status = GroupStatus.REJECTED
        group.submit_error = f"Ядро отклонило группу: {e}"[:500]
        session.commit()
        log.warning("Группа %s отклонена ядром: %s", group.id, e)
        return True
    except CoreUnavailable as e:
        group.submit_error = str(e)[:500]
        session.commit()
        log.warning("Группа %s сохранена, ядро недоступно - будет дослана: %s", group.id, e)
        return False
    group.status = GroupStatus.SUBMITTED
    group.submit_error = None
    session.commit()
    return True


# ---------- 4. Удаление ----------
def delete(session: Session, user: User, group_id: UUID) -> None:
    """Удалить свою группу. Удаление в ядре досылается, если ядро недоступно."""
    group = session.get(QueryGroup, group_id)
    if group is None or group.owner_id != user.id or group.status == GroupStatus.DELETED:
        raise GroupError(404, "Группа не найдена")     # чужую группу не показываем даже как существующую

    was_rejected = group.status == GroupStatus.REJECTED
    group.status = GroupStatus.DELETED
    group.deleted_at = datetime.now()
    group.submit_error = None
    session.commit()
    if was_rejected:
        return                                   # ядро её не принимало

    # Отправляем и для pending: ядро могло принять задание, а ответ потеряться.
    # Если группы в ядре нет, оно ответит 404 - это тоже успех.
    try:
        get_core_client().delete_query_group(group.id)
    except CoreUnavailable as e:
        group.submit_error = f"Удаление не отправлено в ядро: {e}"[:500]
        session.commit()
        log.warning("Группа %s удалена, ядро недоступно - удаление будет дослано: %s", group.id, e)
        return
    log.info("Группа %s удалена пользователем %s", group.id, user.username)


# ---------- 5. Досылка в ядро (планировщик) ----------
def resend_to_core() -> None:
    """Досылка: pending - задания, deleted с submit_error - удаления. Не больше
    QUERY_GROUP_RESEND_BATCH записей за запуск. Потом - состояние из ядра (раздел 6)."""
    client = get_core_client()
    batch = policies.QUERY_GROUP_RESEND_BATCH
    with SessionLocal() as session:
        pending = session.scalars(
            select(QueryGroup).where(QueryGroup.status == GroupStatus.PENDING)
            .order_by(QueryGroup.created_at).limit(batch)).all()
        for group in pending:
            if not _submit(session, client, group):
                break

        unsent_deletes = session.scalars(
            select(QueryGroup).where(QueryGroup.status == GroupStatus.DELETED,
                                     QueryGroup.submit_error.is_not(None)).limit(batch)).all()
        for group in unsent_deletes:
            try:
                client.delete_query_group(group.id)
            except CoreUnavailable as e:
                group.submit_error = f"Удаление не отправлено в ядро: {e}"[:500]
                session.commit()
                break
            group.submit_error = None
            session.commit()
            log.info("Удаление группы %s дослано в ядро", group.id)

    # Сбой синхронизации (база ядра недоступна) досылку не отменяет
    try:
        sync_core_state()
    except Exception as e:
        log.warning("Состояние групп из ядра не обновлено: %s", e)


# ---------- 6. Состояние обработки в ядре (планировщик) ----------
@lru_cache(maxsize=1)
def _core_connector():
    """Один коннектор на процесс: задача идёт раз в минуту."""
    return get_connector()


def _nullable(value) -> str | None:
    return None if pd.isna(value) else str(value)


def _timestamp(value) -> datetime | None:
    return None if pd.isna(value) else pd.Timestamp(value).to_pydatetime()


def sync_core_state() -> int:
    """Копирует из ядра статус, ошибку и отметки раунда (начало замера, «набор закончен») в
    группы, которые ядро приняло (submitted). Возвращает число изменённых групп."""
    core = _core_connector().get_query_groups()
    by_id = {row["group_id"]: row for _, row in core.iterrows()}

    changed = 0
    with SessionLocal() as session:
        groups = session.scalars(
            select(QueryGroup).where(QueryGroup.status == GroupStatus.SUBMITTED)).all()
        for group in groups:
            row = by_id.get(str(group.id))
            if row is None:
                continue
            state = (_nullable(row["status"]), _nullable(row["error"]),
                     _timestamp(row["cycle_started_at"]), _timestamp(row["cycle_finished_at"]))
            if state == (group.core_status, group.core_error, group.cycle_started_at,
                         group.cycle_finished_at):
                continue
            (group.core_status, group.core_error, group.cycle_started_at,
             group.cycle_finished_at) = state
            changed += 1
        session.commit()

    if changed:
        log.info("Состояние групп обновлено из ядра: %d", changed)
    return changed