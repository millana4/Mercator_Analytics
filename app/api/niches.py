# ---------- Товарные ниши: доступные, создание, удаление, подробности ----------
from datetime import date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.guards import require_my_assortment
from app.db.session import get_session
from app.niches import prices, service
from app.niches.models import Niche
from app.niches.service import NicheError
from app.users.models import User

router = APIRouter(prefix="/api/v1/niches", tags=["niches"],
                   dependencies=[Depends(require_my_assortment)])


class NicheIn(BaseModel):
    category: str
    marketplace: str
    geo: str
    description: str | None = None
    reference_url: str | None = None


class NicheOut(BaseModel):
    id: str
    category: str
    marketplace: str
    geo: str
    description: str | None
    reference_url: str | None
    status: str
    is_own: bool
    created_at: datetime
    # состояние обработки в ядре; пусто до первой синхронизации
    core_status: str | None
    search_query: str | None
    core_error: str | None


class AnalogOut(BaseModel):
    """Карточка-аналог ниши. График цены - /api/v1/cards/{sku}/measurements."""
    sku: str
    name: str | None
    url: str | None
    similarity: float


class NichePriceOut(BaseModel):
    """Цены ниши на маркетплейсе за сутки price_date; цены пусты, если карточек с ценой мало."""
    price_date: date
    n_cards: int
    price_p25: float | None
    price_median: float | None
    price_p75: float | None


class LimitsOut(BaseModel):
    used: int
    limit: int
    tariff: str


class DashboardNicheOut(BaseModel):
    """Ниша для блока «Товарная ниша»: подпись - search_query,
    «Подробнее о товарной нише» - description, reference_url и аналоги.
    ready = False - подбор завершён, замеры копятся, расчёта ещё нет."""
    id: str
    search_query: str | None
    description: str | None
    reference_url: str | None
    is_own: bool
    ready: bool


def _out(niche: Niche, user: User) -> NicheOut:
    return NicheOut(id=str(niche.id), category=niche.category, marketplace=niche.marketplace,
                    geo=niche.geo, description=niche.description,
                    reference_url=niche.reference_url, status=niche.status,
                    is_own=niche.owner_id == user.id, created_at=niche.created_at,
                    core_status=niche.core_status, search_query=niche.search_query,
                    core_error=niche.core_error)


def _raise(e: NicheError):
    raise HTTPException(status_code=e.status_code, detail=e.message)


@router.get("")
def list_niches(category: str | None = None, marketplace: str | None = None,
                geo: str | None = None,
                user: User = Depends(get_current_user),
                session: Session = Depends(get_session)) -> list[NicheOut]:
    return [_out(n, user) for n in service.list_available(session, user, category, marketplace, geo)]


# /limits и /dashboard объявлены до /{niche_id}, иначе их имена разбирались бы как id
@router.get("/limits")
def get_limits(user: User = Depends(get_current_user),
               session: Session = Depends(get_session)) -> LimitsOut:
    return LimitsOut(**service.limits(session, user))


@router.get("/dashboard")
def dashboard_niches(category: str, marketplace: str, geo: str,
                     user: User = Depends(get_current_user),
                     session: Session = Depends(get_session)) -> list[DashboardNicheOut]:
    """Ниши с готовым результатом и с завершённым подбором.
    Данные ниши - /api/v1/snapshot?level=niche&level_key=<id>."""
    ready = service.ready_niche_ids(session, category, marketplace, geo)
    return [DashboardNicheOut(id=str(n.id), search_query=n.search_query,
                              description=n.description, reference_url=n.reference_url,
                              is_own=n.owner_id == user.id, ready=str(n.id) in ready)
            for n in service.dashboard(session, user, category, marketplace, geo)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_niche(body: NicheIn,
                 user: User = Depends(get_current_user),
                 session: Session = Depends(get_session)) -> NicheOut:
    try:
        niche = service.create(session, user, body.category, body.marketplace,
                               body.geo, body.description, body.reference_url)
    except NicheError as e:
        _raise(e)
    return _out(niche, user)


@router.get("/{niche_id}")
def get_niche(niche_id: UUID,
              user: User = Depends(get_current_user),
              session: Session = Depends(get_session)) -> NicheOut:
    try:
        return _out(service.get_visible(session, user, niche_id), user)
    except NicheError as e:
        _raise(e)


@router.get("/{niche_id}/analogs")
def niche_analogs(niche_id: UUID,
                  user: User = Depends(get_current_user),
                  session: Session = Depends(get_session)) -> list[AnalogOut]:
    """До 30 самых близких активных карточек ниши, по убыванию близости."""
    try:
        return [AnalogOut(**a) for a in service.analogs(session, user, niche_id)]
    except NicheError as e:
        _raise(e)


@router.get("/{niche_id}/prices")
def niche_prices(niche_id: UUID,
                 user: User = Depends(get_current_user),
                 session: Session = Depends(get_session)) -> NichePriceOut | None:
    """Цены ниши (низкая, средняя, средне-высокая) по последнему расчёту; расчёта ещё нет - null."""
    try:
        niche = service.get_visible(session, user, niche_id)
    except NicheError as e:
        _raise(e)
    row = prices.latest(session, niche.id)
    if row is None:
        return None
    return NichePriceOut(price_date=row.price_date, n_cards=row.n_cards,
                         price_p25=row.price_p25, price_median=row.price_median,
                         price_p75=row.price_p75)


@router.delete("/{niche_id}")
def delete_niche(niche_id: UUID,
                 user: User = Depends(get_current_user),
                 session: Session = Depends(get_session)) -> dict:
    try:
        service.delete(session, user, niche_id)
    except NicheError as e:
        _raise(e)
    return {"id": str(niche_id), "status": "deleted"}