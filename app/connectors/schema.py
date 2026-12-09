# ---------- Каноническая схема: имена колонок и типы, одинаковые у mock и real ----------
import pandas as pd

SETS: dict[str, str] = {
    "set_id": "string",
    "marketplace": "string",
    "category": "string",
    "geo": "string",
    "created_at": "datetime64[ns]",
    "status": "string",  # draft | collecting | active | retired (V18 ядра)
    "activated_at": "datetime64[ns]",  # когда сет стал активным; склейка ряда выдачи
    "retired_at": "datetime64[ns]",    # когда сет выведен (у активных пусто); конец его расчёта
    "season_type": "string",           # spring_summer | autumn_winter (у сетов без сезона пусто)
    "season_year": "Int64",
}

SUBCATEGORIES: dict[str, str] = {
    "subcategory_id": "string",
    "set_id": "string",
    "title": "string",
    "gender": "string",      # из attrs->>'segment' базы ядра
    "layer": "Int64",        # из attrs->>'layer'
}

STRATA: dict[str, str] = {
    "stratum_id": "string",
    "subcategory_id": "string",
    "subcategory": "string",
    "gender": "string",
    "layer": "Int64",
    "item": "string",
    "query": "string",
    "count": "Int64",        # план парсинга (stratum.count)
    "is_seasonal": "boolean",
    "base_share": "Float64",
    "analysis_quota": "Int64",  # квота анализа категории (V18 ядра; в старых дампах пусто)
    "tracked": "boolean",  # «Отслеживать подкатегорию» (subcategory.tracked)
}

CARDS: dict[str, str] = {
    "card_id": "string",
    "stratum_id": "string",
    "sku": "Int64",
    "name": "string",
    "url": "string",
    "collection": "string",
    "status": "string",
    "created_at": "datetime64[ns]",
    "dropped_at": "datetime64[ns]",
    "out_of_stock_since": "datetime64[ns]",
    "last_measured_at": "datetime64[ns]",
}

MEASUREMENTS: dict[str, str] = {
    "card_id": "string",
    "sku": "Int64",
    "parsed_at": "datetime64[ns]",
    "geo": "string",
    "card_price": "Float64",
    "price": "Float64",
    "original_price": "Float64",
    "quantity": "Int64",
    "rating": "Float64",
    "reviews_count": "Int64",
    "parser_id": "string",
}

# Плитка поисковой выдачи (search_snapshot ClickHouse): только поля для повторяемости.
SEARCH_SNAPSHOTS: dict[str, str] = {
    "run_at": "datetime64[ns]",      # плановое время прогона выдачи
    "stratum_id": "string",
    "sku": "string",
}

# Рекомендации по закупкам. Карточка, пригодная для анализа: активный член страты
# (открытое членство) с адресом фото и полным набором (content_txt).
PROD_SPECS_CANDIDATES: dict[str, str] = {
    "stratum_id": "string",
    "card_id": "string",
    "sku": "string",
    "name": "string",
    "url": "string",
}

# Карточка в выдаче страты за окно: в скольких снимках встретилась и средняя позиция.
SEARCH_RANKING: dict[str, str] = {
    "stratum_id": "string",
    "sku": "string",
    "appearances": "Int64",
    "mean_position": "Float64",
}

# Число отзывов по последнему замеру.
REVIEWS: dict[str, str] = {
    "sku": "string",
    "reviews_count": "Int64",
}

# Признаки карточки от нейросети (prod_specs_card ядра): attrs - словарь признаков.
PROD_SPECS_CARDS: dict[str, str] = {
    "card_id": "string",
    "prompt_version": "string",
    "attrs": "object",
}

# Ниша: niche_id = niche.external_id ядра = niche.id аналитики.
# status - статус обработки в ядре (new ... active, failed, deleted).
NICHES: dict[str, str] = {
    "niche_id": "string",
    "marketplace": "string",
    "category": "string",
    "geo": "string",
    "status": "string",
    "search_query": "string",
    "error": "string",
    "target_count": "Int64",
    "plan_count": "Int64",
}

# Группа по запросу: group_id = query_group.external_id ядра = query_group.id аналитики.
# status - статус обработки в ядре; cycle_finished_at - когда ядро закончило набор карточек
# (подбор или недельный донабор), по этой отметке аналитика пересчитывает цены группы;
# cycle_started_at - начало недельного раунда: замеры раньше него для цен группы устарели.
QUERY_GROUPS: dict[str, str] = {
    "group_id": "string",
    "marketplace": "string",
    "category": "string",
    "geo": "string",
    "status": "string",
    "error": "string",
    "cycle_started_at": "datetime64[ns]",  # начало последнего недельного раунда замера
    "cycle_finished_at": "datetime64[ns]",
}

# Состав группы по запросу (query_group_card ядра): state - live | gone.
QUERY_GROUP_CARDS: dict[str, str] = {
    "group_id": "string",
    "card_id": "string",
    "sku": "Int64",
    "name": "string",
    "url": "string",
    "state": "string",
    "added_at": "datetime64[ns]",
}

# Состав ниши: колонки карточки как в CARDS + принадлежность и близость.
# stratum_id пуст у карточек, созданных для ниши.
NICHE_CARDS: dict[str, str] = {
    "niche_id": "string",
    **CARDS,
    "added_at": "datetime64[ns]",     # niche_card.added_at
    "similarity": "Float64",  # niche_candidate.similarity, пусто если кандидата нет
}


def conform(df: pd.DataFrame, spec: dict[str, str]) -> pd.DataFrame:
    """Приводит датафрейм к канонической схеме: порядок колонок и типы.
    Лишние колонки отбрасываются, недостающие - ошибка."""
    missing = set(spec) - set(df.columns)
    if missing:
        raise ValueError(f"В источнике нет колонок: {sorted(missing)}")
    out = df[list(spec)].copy()
    for col, dtype in spec.items():
        if dtype.startswith("datetime"):
            out[col] = to_naive_local(out[col])
        else:
            out[col] = out[col].astype(dtype)
    return out.reset_index(drop=True)


def empty(spec: dict[str, str]) -> pd.DataFrame:
    """Пустой датафрейм канонической схемы (например, в дампе нет таблиц ниш)."""
    return conform(pd.DataFrame(columns=list(spec)), spec)

# Время в проекте локальное (сетка 00:37/12:37 задана в нём же).
# Дампы Postgres приходят со смещением +03:00, ClickHouse и CSV - без него.
# Канон: наивное локальное время, datetime64[ns].
LOCAL_TZ = "Europe/Moscow"


def to_naive_local(values: pd.Series) -> pd.Series:
    out = pd.to_datetime(values, errors="coerce")
    if isinstance(out.dtype, pd.DatetimeTZDtype):
        out = out.dt.tz_convert(LOCAL_TZ).dt.tz_localize(None)
    return out.astype("datetime64[ns]")