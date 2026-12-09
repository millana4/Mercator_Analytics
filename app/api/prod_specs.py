# ---------- Рекомендации по закупкам: страты с готовым анализом и сам анализ ----------
from datetime import date, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.access import subcategories
from app.analytics import active_sets
from app.api.auth import get_current_user
from app.config import policies
from app.db.session import get_session
from app.prod_specs import store, view
from app.users.models import User

router = APIRouter(prefix="/api/v1/prod_specs", tags=["prod-specs"],
                   dependencies=[Depends(get_current_user)])


@router.get("/strata")
def strata(category: str, geo: str, marketplace: str,
           user: User = Depends(get_current_user),
           session: Session = Depends(get_session)) -> dict:
    """Страты активного сета связки с готовым анализом - для выпадающего списка.
    Категория не включена в PROD_SPECS_CATEGORIES - пусто. ready - есть хотя бы одна страта,
    иначе блок на дашборде не показывается."""
    if category not in policies.PROD_SPECS_CATEGORIES:
        return {"ready": False, "strata": []}
    rows = store.list_analyses(session, category=category, geo=geo, marketplace=marketplace,
                               set_ids=active_sets.active_set_ids(category, geo, marketplace))
    items = [view.list_item(r) for r in rows]
    names = subcategories.visible_names(session, user, category)
    if names is not None:                      # бесплатный тариф: только выбранные подкатегории
        items = [i for i in items if i["subcategory"] in names]
    return {"ready": bool(items), "strata": items}


HISTORY_DAYS = 365      # глубина графика динамики признаков


@router.get("/history")
def history(category: str, geo: str, marketplace: str, subcategory: str,
            user: User = Depends(get_current_user),
            session: Session = Depends(get_session)) -> dict:
    """Динамика признаков товаров-маячков подкатегории по неделям за год: weeks (дни запуска),
    n_cards (карточек в эти дни), features - линии field, value, shares (доля карточек, %).
    Категория не включена в PROD_SPECS_CATEGORIES - пусто. Подкатегория вне тарифа - 403."""
    if category not in policies.PROD_SPECS_CATEGORIES:
        return {"weeks": [], "n_cards": [], "features": []}
    if not subcategories.can_see(session, user, category, subcategory):
        raise HTTPException(403, "Подкатегория недоступна на вашем тарифе")
    rows = store.list_history(session, category=category, geo=geo, marketplace=marketplace,
                              since=date.today() - timedelta(days=HISTORY_DAYS))
    return view.history_view(rows, subcategory)


@router.get("/strata/{stratum_id}")
def stratum(stratum_id: UUID, user: User = Depends(get_current_user),
            session: Session = Depends(get_session)) -> dict:
    """Анализ страты: кластеры (название, описание, признаки с частотами, карточки)
    и карточки «Прочее». Не активный сет или не включённая категория - 404."""
    row = store.get_analysis(session, str(stratum_id))
    if row is None or not _visible(row):
        raise HTTPException(404, "Анализ страты не найден")
    if not subcategories.can_see(session, user, row.category,
                                 view.subcategory_of(row.stratum_label)):
        raise HTTPException(403, "Подкатегория недоступна на вашем тарифе")
    return view.detail_view(row)


def _visible(row) -> bool:
    if row.category not in policies.PROD_SPECS_CATEGORIES:
        return False
    shown = active_sets.active_set_ids(row.category, row.geo, row.marketplace)
    return shown is None or str(row.source_set_id) in shown