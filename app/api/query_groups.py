# ---------- Группы по запросам: таблица пользователя, загрузка CSV, ручной ввод, удаление ----------
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.guards import require_my_assortment
from app.config import policies
from app.db.session import get_session
from app.query_groups import parsing, prices, service
from app.query_groups.models import QueryGroup, QueryGroupPrice
from app.query_groups.service import GroupError
from app.users.models import User

router = APIRouter(prefix="/api/v1/query_groups", tags=["query_groups"],
                   dependencies=[Depends(require_my_assortment)])

MAX_MANUAL_ROWS = 500


class GroupOut(BaseModel):
    id: str
    category: str
    marketplace: str
    geo: str
    level2: str
    level3: str
    level4: str
    search_query: str
    status: str                        # pending | submitted | rejected
    submit_error: str | None
    created_at: datetime
    # состояние обработки в ядре; пусто до первой синхронизации
    core_status: str | None
    core_error: str | None
    cycle_finished_at: datetime | None
    # последний пересчёт цен; пусто, пока пересчёта не было
    calculated_at: datetime | None
    priced_cards: int | None  # карточек с ценой в расчёте
    price_p25: float | None  # «Низкая»; пусто, если карточек с ценой мало
    price_median: float | None  # «Средняя»
    price_p75: float | None  # «Средне-высокая»


class PricePointOut(BaseModel):
    """Один пересчёт цен группы - точка графика трёх линий."""
    calculated_at: datetime
    cycle_finished_at: datetime
    priced_cards: int
    price_p25: float | None
    price_median: float | None
    price_p75: float | None


class GroupCardOut(BaseModel):
    """Карточка группы. График цены - /api/v1/cards/{sku}/measurements."""
    sku: str
    name: str | None
    url: str | None
    last_price: float | None
    last_price_at: datetime | None


class LimitsOut(BaseModel):
    used: int
    limit: int
    tariff: str


class AddedOut(BaseModel):
    added: int                         # сколько новых групп сохранено
    duplicates: int                    # сколько строк пропущено как повторы
    used: int
    limit: int


class RowIn(BaseModel):
    level2: str
    level3: str
    level4: str


class RowsIn(BaseModel):
    category: str
    marketplace: str
    geo: str
    rows: list[RowIn] = Field(min_length=1, max_length=MAX_MANUAL_ROWS)


def _out(group: QueryGroup, price: QueryGroupPrice | None = None) -> GroupOut:
    return GroupOut(id=str(group.id), category=group.category, marketplace=group.marketplace,
                    geo=group.geo, level2=group.level2, level3=group.level3,
                    level4=group.level4, search_query=group.search_query, status=group.status,
                    submit_error=group.submit_error, created_at=group.created_at,
                    core_status=group.core_status, core_error=group.core_error,
                    cycle_finished_at=group.cycle_finished_at,
                    calculated_at=price.computed_at if price else None,
                    priced_cards=price.n_cards if price else None,
                    price_p25=price.price_p25 if price else None,
                    price_median=price.price_median if price else None,
                    price_p75=price.price_p75 if price else None)


def _raise(e: GroupError):
    raise HTTPException(status_code=e.status_code, detail=e.message)


async def _raw_body(request: Request) -> bytes:
    return await request.body()


# Постоянные пути объявлены до /{group_id}, иначе их имена разбирались бы как id
@router.get("")
def list_groups(category: str | None = None, marketplace: str | None = None,
                geo: str | None = None,
                user: User = Depends(get_current_user),
                session: Session = Depends(get_session)) -> list[GroupOut]:
    """Таблица групп пользователя (чужие не видны) с последним пересчётом цен."""
    groups = service.list_own(session, user, category, marketplace, geo)
    latest = prices.latest_for_groups(session, [g.id for g in groups])
    return [_out(g, latest.get(g.id)) for g in groups]


@router.get("/limits")
def get_limits(user: User = Depends(get_current_user),
               session: Session = Depends(get_session)) -> LimitsOut:
    return LimitsOut(**service.limits(session, user))


@router.get("/template")
def get_template() -> Response:
    """Шаблон таблицы (CSV с примером строки)."""
    return Response(content=parsing.template_csv().encode("utf-8"),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="query_groups_template.csv"'})


@router.post("/upload", status_code=status.HTTP_201_CREATED)
def upload_csv(category: str, marketplace: str, geo: str,
               raw: bytes = Depends(_raw_body),
               user: User = Depends(get_current_user),
               session: Session = Depends(get_session)) -> AddedOut:
    """Загрузка таблицы: тело запроса - сам CSV-файл (Content-Type: text/csv),
    связка - в параметрах адреса."""
    if len(raw) > policies.QUERY_GROUP_MAX_CSV_BYTES:
        raise HTTPException(413, f"Файл больше {policies.QUERY_GROUP_MAX_CSV_BYTES // 1000} КБ")
    try:
        return AddedOut(**service.add_from_csv(session, user, category, marketplace, geo, raw))
    except GroupError as e:
        _raise(e)


@router.post("/rows", status_code=status.HTTP_201_CREATED)
def add_rows(body: RowsIn,
             user: User = Depends(get_current_user),
             session: Session = Depends(get_session)) -> AddedOut:
    """Ручной ввод строк таблицы."""
    rows = [(r.level2, r.level3, r.level4) for r in body.rows]
    try:
        return AddedOut(**service.add_from_rows(session, user, body.category, body.marketplace,
                                                body.geo, rows))
    except GroupError as e:
        _raise(e)


@router.get("/{group_id}/cards")
def group_cards(group_id: UUID,
                user: User = Depends(get_current_user),
                session: Session = Depends(get_session)) -> list[GroupCardOut]:
    """Раскрытие группы: её живые карточки с последней ценой."""
    try:
        return [GroupCardOut(**c) for c in prices.group_cards(session, user, group_id)]
    except GroupError as e:
        _raise(e)


@router.get("/{group_id}/history")
def group_history(group_id: UUID,
                  user: User = Depends(get_current_user),
                  session: Session = Depends(get_session)) -> list[PricePointOut]:
    """«Подробнее»: все пересчёты цен группы от старых к новым - три линии графика."""
    try:
        points = prices.history(session, user, group_id)
    except GroupError as e:
        _raise(e)
    return [PricePointOut(calculated_at=p.computed_at, cycle_finished_at=p.cycle_finished_at,
                          priced_cards=p.n_cards, price_p25=p.price_p25,
                          price_median=p.price_median, price_p75=p.price_p75)
            for p in points]


@router.delete("/{group_id}")
def delete_group(group_id: UUID,
                 user: User = Depends(get_current_user),
                 session: Session = Depends(get_session)) -> dict:
    try:
        service.delete(session, user, group_id)
    except GroupError as e:
        _raise(e)
    return {"id": str(group_id), "status": "deleted"}