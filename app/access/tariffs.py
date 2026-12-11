# ---------- Тарифы и что в них входит ----------
FREE = "free"
SAAS = "saas"
CORPORATE = "corporate"

# Функции, которые включает тариф
ALL_SUBCATEGORIES = "all_subcategories"   # все подкатегории и признаки маячков по ним
MY_ASSORTMENT = "my_assortment"           # «Мой ассортимент»: ниши и группы по запросам
CATEGORY_DYNAMICS = "category_dynamics"   # динамика цен по категории целиком (блок «Категория»)

# Тариф -> набор функций. Новый тариф - новая строка (в базе тариф хранится строкой).
# У бесплатного тарифа только две подкатегории, выбранные администратором: без динамики по категории.
FEATURES: dict[str, frozenset[str]] = {
    FREE: frozenset(),
    SAAS: frozenset({ALL_SUBCATEGORIES, CATEGORY_DYNAMICS}),
    CORPORATE: frozenset({ALL_SUBCATEGORIES, CATEGORY_DYNAMICS, MY_ASSORTMENT}),
}
TARIFFS = tuple(FEATURES)


def is_known(tariff: str) -> bool:
    return tariff in FEATURES


def has_feature(tariff: str, feature: str) -> bool:
    """Неизвестный тариф считается бесплатным: лишнего он не откроет."""
    return feature in FEATURES.get(tariff, FEATURES[FREE])