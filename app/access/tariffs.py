# ---------- Тарифы и что в них входит ----------
FREE = "free"
SAAS = "saas"
CORPORATE = "corporate"

# Функции, которые включает тариф
ALL_SUBCATEGORIES = "all_subcategories"   # все подкатегории и признаки маячков по ним
MY_ASSORTMENT = "my_assortment"           # «Мой ассортимент»: ниши и группы по запросам

# Тариф -> набор функций. Новый тариф - новая строка (в базе тариф хранится строкой).
# У бесплатного тарифа только категория и две подкатегории, выбранные администратором.
FEATURES: dict[str, frozenset[str]] = {
    FREE: frozenset(),
    SAAS: frozenset({ALL_SUBCATEGORIES}),
    CORPORATE: frozenset({ALL_SUBCATEGORIES, MY_ASSORTMENT}),
}
TARIFFS = tuple(FEATURES)


def is_known(tariff: str) -> bool:
    return tariff in FEATURES


def has_feature(tariff: str, feature: str) -> bool:
    """Неизвестный тариф считается бесплатным: лишнего он не откроет."""
    return feature in FEATURES.get(tariff, FEATURES[FREE])