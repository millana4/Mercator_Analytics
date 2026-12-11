# ---------- Тарифы: какие функции входят ----------
from app.access import tariffs


def test_free_has_no_paid_features():
    assert not tariffs.has_feature(tariffs.FREE, tariffs.ALL_SUBCATEGORIES)
    assert not tariffs.has_feature(tariffs.FREE, tariffs.MY_ASSORTMENT)
    assert not tariffs.has_feature(tariffs.FREE, tariffs.CATEGORY_DYNAMICS)


def test_saas_has_all_subcategories_but_not_my_assortment():
    assert tariffs.has_feature(tariffs.SAAS, tariffs.ALL_SUBCATEGORIES)
    assert tariffs.has_feature(tariffs.SAAS, tariffs.CATEGORY_DYNAMICS)
    assert not tariffs.has_feature(tariffs.SAAS, tariffs.MY_ASSORTMENT)


def test_corporate_has_everything():
    assert tariffs.has_feature(tariffs.CORPORATE, tariffs.ALL_SUBCATEGORIES)
    assert tariffs.has_feature(tariffs.CORPORATE, tariffs.MY_ASSORTMENT)
    assert tariffs.has_feature(tariffs.CORPORATE, tariffs.CATEGORY_DYNAMICS)


def test_unknown_tariff_is_treated_as_free():
    assert not tariffs.is_known("enterprise")
    assert not tariffs.has_feature("enterprise", tariffs.ALL_SUBCATEGORIES)
    assert not tariffs.has_feature("enterprise", tariffs.CATEGORY_DYNAMICS)