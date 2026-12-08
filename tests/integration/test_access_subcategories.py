# ---------- Видимость подкатегорий по тарифу ----------
from uuid import uuid4

from app.access.subcategories import can_see, visible_names
from app.users.models import FreeSubcategory, User

KIDS = "kids_clothing"
GIRLS_BLOUSES = "Блузы и рубашки, девочки"
BOYS_OUTERWEAR = "Верхняя одежда, мальчики"
BOYS_TSHIRTS = "Футболки, мальчики"


def _user(tariff: str) -> User:
    return User(username=f"t-{uuid4().hex[:8]}", password_hash="x", tariff=tariff)


def _choose_free(session) -> None:
    session.add_all([FreeSubcategory(category=KIDS, subcategory=GIRLS_BLOUSES),
                     FreeSubcategory(category=KIDS, subcategory=BOYS_OUTERWEAR)])
    session.flush()


def test_free_user_sees_only_chosen_subcategories(db_session):
    _choose_free(db_session)
    user = _user("free")

    assert visible_names(db_session, user, KIDS) == {GIRLS_BLOUSES, BOYS_OUTERWEAR}
    assert can_see(db_session, user, KIDS, GIRLS_BLOUSES)
    assert not can_see(db_session, user, KIDS, BOYS_TSHIRTS)


def test_free_subcategories_are_per_category(db_session):
    _choose_free(db_session)

    assert visible_names(db_session, _user("free"), "clothing") == set()


def test_free_user_sees_nothing_until_admin_chooses(db_session):
    user = _user("free")

    assert visible_names(db_session, user, KIDS) == set()
    assert not can_see(db_session, user, KIDS, GIRLS_BLOUSES)


def test_saas_and_corporate_see_everything(db_session):
    _choose_free(db_session)

    for tariff in ("saas", "corporate"):
        user = _user(tariff)
        assert visible_names(db_session, user, KIDS) is None
        assert can_see(db_session, user, KIDS, BOYS_TSHIRTS)