# ---------- Проверка доступа к данным аналитики по тарифу ----------
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.access import subcategories, tariffs
from app.api.auth import get_current_user
from app.niches import service as niches
from app.users.models import User


def check_level_access(session: Session, user: User, category: str, level: str,
                       level_key: str) -> None:
    """Пускает пользователя к снепшоту уровня или отвечает 403/404.
    category - по функции «динамика по категории»; subcategory - по списку тарифа;
    niche - «Мой ассортимент» и своя ниша."""
    if level == "category":
        if not tariffs.has_feature(user.tariff, tariffs.CATEGORY_DYNAMICS):
            raise HTTPException(403, "Динамика по категории недоступна на вашем тарифе")
        return
    if level == "niche":
        if not tariffs.has_feature(user.tariff, tariffs.MY_ASSORTMENT):
            raise HTTPException(403, "«Мой ассортимент» недоступен на вашем тарифе")
        try:
            niches.get_visible(session, user, UUID(level_key))
        except (ValueError, niches.NicheError):
            raise HTTPException(404, "Ниша не найдена")
        return
    if level == "subcategory":
        if not subcategories.can_see(session, user, category, subcategories.display_name(level_key)):
            raise HTTPException(403, "Подкатегория недоступна на вашем тарифе")
        return
    if not tariffs.has_feature(user.tariff, tariffs.ALL_SUBCATEGORIES):   # item и прочее
        raise HTTPException(403, "Уровень недоступен на вашем тарифе")


def require_my_assortment(user: User = Depends(get_current_user)) -> User:
    """Зависимость маршрутов «Мой ассортимент»: функция входит в тариф, иначе 403."""
    if not tariffs.has_feature(user.tariff, tariffs.MY_ASSORTMENT):
        raise HTTPException(403, "«Мой ассортимент» недоступен на вашем тарифе")
    return user