# ---------- Какие подкатегории видит пользователь ----------
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.access import tariffs
from app.db.models import AnalysisRun
from app.prod_specs.runner import GENDER_LABELS
from app.users.models import FreeSubcategory, User

# level_key уровня subcategory: «Блузы и рубашки (f, слой 1)»
_LEVEL_KEY = re.compile(r"^(?P<name>.+) \((?P<code>[^,()]+), слой \d+\)$")


def display_name(level_key: str) -> str:
    """Название подкатегории, как на дашборде и в рекомендациях по закупкам:
    «Блузы и рубашки (f, слой 1)» -> «Блузы и рубашки, девочки». Пол не из списка
    (например u) - ключ как есть, так же делает subcategory_label в prod_specs."""
    match = _LEVEL_KEY.match(level_key or "")
    if match and match["code"] in GENDER_LABELS:
        return f"{match['name']}, {GENDER_LABELS[match['code']]}"
    return level_key


def free_names(session: Session, category: str) -> set[str]:
    """Подкатегории категории, открытые на бесплатном тарифе (выбирает администратор)."""
    return set(session.scalars(
        select(FreeSubcategory.subcategory).where(FreeSubcategory.category == category)))


def visible_names(session: Session, user: User, category: str) -> set[str] | None:
    """Названия подкатегорий (в дашбордном виде), доступные пользователю.
    None - доступны все (тариф с функцией ALL_SUBCATEGORIES)."""
    if tariffs.has_feature(user.tariff, tariffs.ALL_SUBCATEGORIES):
        return None
    return free_names(session, category)


def can_see(session: Session, user: User, category: str, name: str) -> bool:
    """name - подкатегория в дашбордном виде."""
    names = visible_names(session, user, category)
    return names is None or name in names


def available_names(session: Session, category: str) -> list[str]:
    """Подкатегории категории, по которым есть расчёты, в дашбордном виде. Из них
    администратор выбирает бесплатные."""
    keys = session.scalars(
        select(AnalysisRun.level_key)
        .where(AnalysisRun.category == category, AnalysisRun.level == "subcategory")
        .distinct())
    return sorted({display_name(key) for key in keys})


def set_free(session: Session, category: str, names: list[str]) -> list[str]:
    """Заменяет набор бесплатных подкатегорий категории; коммитит вызывающий."""
    session.execute(delete(FreeSubcategory).where(FreeSubcategory.category == category))
    for name in names:
        session.add(FreeSubcategory(category=category, subcategory=name))
    session.flush()
    return sorted(names)