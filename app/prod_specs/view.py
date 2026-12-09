# ---------- Рекомендации по закупкам: вид анализа страты для дашборда ----------
# Из записи prod_specs_analysis собирается то, что показывается закупщику: кластеры
# (название, собирательное описание, типичные признаки, признаки с частотами, карточки)
# и карточки группы «Прочее». Пояснение модели о группировке и вводные фразы не отдаются:
# тексты вокруг списков живут во фронтенде.
from app.prod_specs.analysis import FIELD_ORDER


def card_item(card: dict) -> dict:
    """Карточка кластера: sku числом (как у участников события), название, ссылка."""
    sku = str(card.get("sku", ""))
    return {"sku": int(sku) if sku.isdigit() else sku,
            "name": card.get("name"), "url": card.get("url")}


def features(frequencies: dict | None) -> list[dict]:
    """Признаки с частотами списком в порядке показа: известные по схеме, затем остальные.
    JSONB не хранит порядок ключей, поэтому порядок задаётся здесь."""
    freq = frequencies or {}
    fields = [f for f in FIELD_ORDER if f in freq] + sorted(f for f in freq if f not in FIELD_ORDER)
    return [{"field": f, "values": [{"value": i["value"], "count": i["count"]} for i in freq[f]]}
            for f in fields]


def cluster_view(group: dict) -> dict:
    cards = group.get("cards") or []
    return {"title": group.get("title"),
            "n_cards": group.get("n_cards", len(cards)),
            "summary": group.get("summary"),
            "typical": list(group.get("description") or []),
            "features": features(group.get("frequencies")),
            "cards": [card_item(c) for c in cards]}


def _groups(row) -> list[dict]:
    return (row.result or {}).get("groups") or []


def subcategory_of(stratum_label: str) -> str:
    """Название подкатегории из подписи страты: часть до «: » (формат подписи -
    «Блузы и рубашки, девочки: Рубашка»); подпись без предмета - целиком."""
    return (stratum_label or "").split(": ", 1)[0]


def list_item(row) -> dict:
    """Строка списка страт для выпадающего меню. subcategory - название подкатегории
    точно как в блоке «Подкатегория». cluster_titles - названия кластеров (без «Прочее») в
    порядке detail_view: по ним фронтенд строит список товарных ниш без уровня подкатегорий."""
    return {"stratum_id": str(row.stratum_id), "label": row.stratum_label,
            "subcategory": subcategory_of(row.stratum_label),
            "n_cards": row.n_cards,
            "clusters": sum(1 for g in _groups(row) if not g.get("other")),
            "cluster_titles": [g.get("title") for g in _groups(row) if not g.get("other")],
            "analyzed_at": row.analyzed_at}


def detail_view(row) -> dict:
    """Анализ страты: кластеры и карточки «Прочее» отдельным списком."""
    groups = _groups(row)
    return {"stratum_id": str(row.stratum_id), "label": row.stratum_label,
            "category": row.category, "geo": row.geo, "marketplace": row.marketplace,
            "analyzed_at": row.analyzed_at, "n_cards": row.n_cards,
            "clusters": [cluster_view(g) for g in groups if not g.get("other")],
            "other_cards": [card_item(c) for g in groups if g.get("other")
                            for c in g.get("cards") or []]}


def history_view(rows, subcategory: str) -> dict:
    """Динамика признаков подкатегории по неделям для одного графика.
    rows - строки истории (run_date, stratum_label, n_cards, frequencies); берутся страты
    подкатегории. На каждый день запуска карточки и счётчики значений всех страт
    суммируются, доля признака = его карточки / все карточки подкатегории в этот день, %.
    weeks - дни запуска по возрастанию (ISO), n_cards - карточек в эти дни, features - линии:
    field, value, shares (% по дням; 0, если значения в этот день не было). Порядок:
    признаки по схеме, внутри - по убыванию последней доли."""
    days: dict = {}
    for r in rows:
        if subcategory_of(r.stratum_label) != subcategory:
            continue
        day = days.setdefault(r.run_date, {"n": 0, "counts": {}})
        day["n"] += int(r.n_cards)
        for field, items in (r.frequencies or {}).items():
            for item in items:
                key = (field, item["value"])
                day["counts"][key] = day["counts"].get(key, 0) + int(item["count"])
    dates = sorted(days)
    keys = {k for d in days.values() for k in d["counts"]}

    def shares(key) -> list:
        return [round(100 * days[d]["counts"].get(key, 0) / days[d]["n"], 1) if days[d]["n"] else None
                for d in dates]

    lines = [{"field": f, "value": v, "shares": shares((f, v))} for f, v in keys]
    order = {f: i for i, f in enumerate(FIELD_ORDER)}
    lines.sort(key=lambda ln: (order.get(ln["field"], len(order)), -(ln["shares"][-1] or 0), ln["value"]))
    return {"weeks": [d.isoformat() for d in dates], "n_cards": [days[d]["n"] for d in dates],
            "features": lines}
