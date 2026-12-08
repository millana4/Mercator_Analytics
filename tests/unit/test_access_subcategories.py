# ---------- Перевод названия подкатегории из расчётов в дашбордный вид ----------
from app.access.subcategories import display_name


def test_girls_and_boys_codes_are_translated():
    assert display_name("Блузы и рубашки (f, слой 1)") == "Блузы и рубашки, девочки"
    assert display_name("Верхняя одежда (m, слой 3)") == "Верхняя одежда, мальчики"


def test_name_with_commas_is_kept():
    assert display_name("Брюки, джинсы и шорты (m, слой 1)") == "Брюки, джинсы и шорты, мальчики"


def test_babies_code_is_translated():
    assert display_name("Платья и юбки (b, слой 1)") == "Платья и юбки, малыши"


def test_unknown_gender_and_plain_keys_stay_as_is():
    assert display_name("Брюки (u, слой 1)") == "Брюки (u, слой 1)"
    assert display_name("kids_clothing") == "kids_clothing"