# ---------- Администратор: тарифы пользователей и бесплатные подкатегории ----------
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import subcategories, tariffs
from app.api.auth import require_admin
from app.config import policies
from app.db.session import get_session
from app.niches import service as niches
from app.query_groups import service as groups
from app.users.models import User

logger = logging.getLogger(__name__)

# Свой префикс: /api/v1/admin целиком отдан шлюзу в ядро
router = APIRouter(prefix="/api/v1/access", tags=["access-admin"],
                   dependencies=[Depends(require_admin)])


class UserOut(BaseModel):
    username: str
    tariff: str
    niche_limit: int | None            # заданный администратором; None - по умолчанию
    niche_limit_effective: int         # действующий лимит
    niches_used: int
    query_group_limit: int | None  # заданный администратором; None - по умолчанию
    query_group_limit_effective: int
    query_groups_used: int
    is_admin: bool


class UserPatch(BaseModel):
    tariff: str | None = None
    niche_limit: int | None = Field(None, ge=0, le=1000)
    query_group_limit: int | None = Field(None, ge=0, le=10000)


class FreeSubcategoriesOut(BaseModel):
    category: str
    limit: int                         # сколько подкатегорий можно открыть
    chosen: list[str]
    available: list[str]               # по каким есть расчёты


class FreeSubcategoriesIn(BaseModel):
    category: str
    subcategories: list[str]


def _user_out(session: Session, user: User) -> UserOut:
    return UserOut(username=user.username, tariff=user.tariff, niche_limit=user.niche_limit,
                   niche_limit_effective=niches.niche_limit(user),
                   niches_used=niches.active_owned_count(session, user.id),
                   query_group_limit=user.query_group_limit,
                   query_group_limit_effective=groups.group_limit(user),
                   query_groups_used=groups.active_count(session, user.id),
                   is_admin=bool(user.is_admin))


def _free_out(session: Session, category: str) -> FreeSubcategoriesOut:
    return FreeSubcategoriesOut(
        category=category, limit=policies.FREE_SUBCATEGORIES_PER_CATEGORY,
        chosen=sorted(subcategories.free_names(session, category)),
        available=subcategories.available_names(session, category))


@router.get("/users")
def list_users(session: Session = Depends(get_session)) -> list[UserOut]:
    users = session.scalars(select(User).order_by(User.username))
    return [_user_out(session, u) for u in users]


@router.patch("/users/{username}")
def update_user(username: str, body: UserPatch, admin: User = Depends(require_admin),
                session: Session = Depends(get_session)) -> UserOut:
    """Тариф и/или лимиты (ниш, групп по запросам). Поле не передано - не меняется;
    niche_limit / query_group_limit: null - вернуть лимит по умолчанию."""
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        raise HTTPException(404, "Пользователь не найден")
    if "tariff" in body.model_fields_set:
        if body.tariff is None or not tariffs.is_known(body.tariff):
            raise HTTPException(400, f"Неизвестный тариф. Доступны: {', '.join(tariffs.TARIFFS)}")
        user.tariff = body.tariff
    if "niche_limit" in body.model_fields_set:
        user.niche_limit = body.niche_limit
    if "query_group_limit" in body.model_fields_set:
        user.query_group_limit = body.query_group_limit
    session.commit()
    logger.info("Доступ: %s изменил %s: тариф=%s, лимит ниш=%s, лимит групп=%s",
                admin.username, user.username, user.tariff, user.niche_limit,
                user.query_group_limit)
    return _user_out(session, user)


@router.get("/free-subcategories")
def get_free_subcategories(category: str,
                           session: Session = Depends(get_session)) -> FreeSubcategoriesOut:
    return _free_out(session, category)


@router.put("/free-subcategories")
def put_free_subcategories(body: FreeSubcategoriesIn, admin: User = Depends(require_admin),
                           session: Session = Depends(get_session)) -> FreeSubcategoriesOut:
    """Заменяет набор бесплатных подкатегорий категории."""
    names = list(dict.fromkeys(n.strip() for n in body.subcategories if n.strip()))
    limit = policies.FREE_SUBCATEGORIES_PER_CATEGORY
    if len(names) > limit:
        raise HTTPException(400, f"На бесплатном тарифе не больше {limit} подкатегорий на категорию")
    available = set(subcategories.available_names(session, body.category))
    unknown = [n for n in names if n not in available]
    if unknown:
        raise HTTPException(400, f"Нет расчётов по подкатегориям: {', '.join(unknown)}")
    subcategories.set_free(session, body.category, names)
    session.commit()
    logger.info("Доступ: %s задал бесплатные подкатегории %s: %s",
                admin.username, body.category, names)
    return _free_out(session, body.category)