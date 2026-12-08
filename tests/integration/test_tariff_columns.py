# ---------- Тариф пользователя, лимит ниш, бесплатные подкатегории ----------
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.users.models import FreeSubcategory, User


def make_user(**kwargs) -> User:
    return User(username=f"t-{uuid4().hex[:8]}", password_hash="x", **kwargs)


def test_new_user_is_free_without_niche_limit(db_session):
    user = make_user()
    db_session.add(user)
    db_session.flush()

    assert user.tariff == "free"
    assert user.niche_limit is None


def test_tariff_and_niche_limit_are_saved(db_session):
    user = make_user(tariff="corporate", niche_limit=5)
    db_session.add(user)
    db_session.flush()
    db_session.expire(user)

    assert user.tariff == "corporate" and user.niche_limit == 5


def test_same_subcategory_in_other_category_is_allowed(db_session):
    db_session.add(FreeSubcategory(category="kids_clothing", subcategory="Куртки, мальчики"))
    db_session.add(FreeSubcategory(category="clothing", subcategory="Куртки, мальчики"))

    db_session.flush()                                  # не падает


def test_free_subcategory_pair_is_unique(db_session):
    db_session.add(FreeSubcategory(category="kids_clothing", subcategory="Куртки, мальчики"))
    db_session.flush()

    db_session.add(FreeSubcategory(category="kids_clothing", subcategory="Куртки, мальчики"))
    with pytest.raises(IntegrityError):
        db_session.flush()