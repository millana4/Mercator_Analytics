# ---------- MockConnector: дампы Postgres (.sql) + выгрузка ClickHouse (.csv) ----------
import json
import re
from datetime import datetime
from functools import cached_property
from pathlib import Path

import pandas as pd

from app.connectors import schema


def parse_copy_block(sql_text: str, table: str) -> pd.DataFrame:
    """Достаёт данные таблицы из блока COPY ... FROM stdin; в pg-дампе."""
    lines = sql_text.splitlines()
    start, cols = None, None
    pattern = re.compile(rf"^COPY public\.{table} \(([^)]+)\) FROM stdin;\s*$")
    for i, line in enumerate(lines):
        m = pattern.match(line)
        if m:
            cols = [c.strip() for c in m.group(1).split(",")]
            start = i + 1
            break
    if start is None:
        raise ValueError(f"В дампе нет блока COPY для таблицы {table}")

    rows = []
    for line in lines[start:]:
        if line == "\\.":
            break
        rows.append([None if p == "\\N" else p for p in line.split("\t")])
    return pd.DataFrame(rows, columns=cols)


def has_copy_block(sql_text: str, table: str) -> bool:
    """Есть ли в дампе блок COPY таблицы. Пустая таблица блок тоже даёт."""
    return re.search(rf"^COPY public\.{table} \(", sql_text, re.MULTILINE) is not None


_COPY_ESCAPES = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def unescape_copy(value: str) -> str:
    """Снимает экранирование текстового формата COPY: \\\\ -> \\, \\n, \\t и т. п.
    Нужно для JSON в дампе: COPY удваивает обратные слэши и ломает его."""
    return re.sub(r"\\(.)", lambda m: _COPY_ESCAPES.get(m.group(1), m.group(1)),
                  value, flags=re.DOTALL)


class MockConnector:
    """Читает выгруженные дампы. Схема на выходе - та же, что у RealConnector."""

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)

    # ---------- 1. Поиск свежих файлов ----------
    def _latest(self, pattern: str) -> Path:
        files = sorted(self.data_dir.glob(pattern))
        if not files:
            raise FileNotFoundError(f"В {self.data_dir} нет файлов по шаблону {pattern}")
        return files[-1]          # имена содержат дату, поэтому последний = свежий

    @cached_property
    def _dump(self) -> str:
        return self._latest("pg_*.sql").read_text(encoding="utf-8")

    # ---------- 2. Справочники и структура ----------
    @cached_property
    def _raw(self) -> dict[str, pd.DataFrame]:
        return {t: parse_copy_block(self._dump, t)
                for t in ("marketplace", "geo", "category", "set",
                          "subcategory", "stratum", "card")}

    @cached_property
    def _stratum_card(self) -> pd.DataFrame | None:
        """Состав страт (V19: карточка - товар, членство в стратах - stratum_card).
        None - дамп до V19: страта карточки в card.stratum_id."""
        if not has_copy_block(self._dump, "stratum_card"):
            return None
        return parse_copy_block(self._dump, "stratum_card")

    def _open_stratum_of(self, card_ids: pd.Series) -> pd.Series:
        """Страта открытого членства карточки (для состава ниш); у дампа до V19 - card.stratum_id."""
        sm = self._stratum_card
        if sm is None:
            return card_ids.map(self._raw["card"].set_index("id")["stratum_id"])
        open_sm = sm[sm["removed_at"].isna()].drop_duplicates("card_id", keep="last")
        return card_ids.map(open_sm.set_index("card_id")["stratum_id"])

    def get_sets(self) -> pd.DataFrame:
        s = self._raw["set"].copy()
        for ref in ("marketplace", "geo", "category"):
            titles = self._raw[ref].set_index("id")["title"]
            s[ref] = s[f"{ref}_id"].map(titles)
        # дамп до V18: статусов нет - все сеты активные, активированы при создании
        if "status" not in s.columns:
            s["status"] = "active"
        if "activated_at" not in s.columns:
            s["activated_at"] = s["created_at"]
        # сезон и вывод сета - с V18; в старом дампе пусто
        for col in ("retired_at", "season_type", "season_year"):
            if col not in s.columns:
                s[col] = None
        s["season_year"] = pd.to_numeric(s["season_year"], errors="coerce")
        return schema.conform(s.rename(columns={"id": "set_id"}), schema.SETS)

    def get_subcategories(self, set_id: str) -> pd.DataFrame:
        sc = self._raw["subcategory"]
        sc = sc[sc["set_id"] == set_id].copy()
        attrs = sc["attrs"].apply(lambda a: json.loads(a) if a else {})
        sc["gender"] = attrs.apply(lambda a: a.get("segment"))
        sc["layer"] = attrs.apply(lambda a: a.get("layer"))
        return schema.conform(sc.rename(columns={"id": "subcategory_id"}), schema.SUBCATEGORIES)

    def get_strata(self, set_id: str) -> pd.DataFrame:
        sub = self.get_subcategories(set_id)
        st = self._raw["stratum"].rename(columns={"id": "stratum_id"})
        st = st.merge(sub.rename(columns={"title": "subcategory"}),
                      on="subcategory_id", how="inner")
        st["is_seasonal"] = st["is_seasonal"] == "t"
        # квота анализа и «Отслеживать подкатегорию» - с V18; в старом дампе их нет
        if "analysis_quota" not in st.columns:
            st["analysis_quota"] = None
        st["analysis_quota"] = pd.to_numeric(st["analysis_quota"], errors="coerce")
        raw_sub = self._raw["subcategory"]
        if "tracked" in raw_sub.columns:
            st["tracked"] = st["subcategory_id"].map(raw_sub.set_index("id")["tracked"]) == "t"
        else:
            st["tracked"] = False
        return schema.conform(st, schema.STRATA)

    def get_cards(self, set_id: str) -> pd.DataFrame:
        """Карточки сета. V19: через состав страт; закрытое членство - карточка для этого
        сета выбыла (status dropped, dropped_at - закрытие членства), даже если товар
        снова в обходе ради другого сета или ниши."""
        strata_ids = set(self.get_strata(set_id)["stratum_id"])
        c = self._raw["card"].rename(columns={"id": "card_id"})
        sm = self._stratum_card
        if sm is None:
            c = c[c["stratum_id"].isin(strata_ids)]
            return schema.conform(c, schema.CARDS)
        members = sm[sm["stratum_id"].isin(strata_ids)][["card_id", "stratum_id", "removed_at"]]
        c = c.drop(columns=["stratum_id"], errors="ignore").merge(members, on="card_id", how="inner")
        closed = c["removed_at"].notna()
        c.loc[closed, "status"] = "dropped"
        c.loc[closed, "dropped_at"] = c.loc[closed, "removed_at"]
        return schema.conform(c, schema.CARDS)

    # ---------- 3. Замеры ----------
    def get_measurements(self, skus: list[int], date_from: datetime | None = None,
                          date_to: datetime | None = None) -> pd.DataFrame:
        m = pd.read_csv(self._latest("ch_measurement_*.csv"), na_values=["\\N"])
        m["parsed_at"] = pd.to_datetime(m["parsed_at"], errors="coerce")
        m = m[m["sku"].isin(skus)]
        if date_from is not None:
            m = m[m["parsed_at"] >= date_from]
        if date_to is not None:
            m = m[m["parsed_at"] < date_to]
        return schema.conform(m, schema.MEASUREMENTS)

    # ---------- 4. Поисковая выдача ----------
    def get_search_snapshots(self, set_id: str,
                             date_from: datetime | None = None) -> pd.DataFrame:
        """Плитки выдачи сета из свежей выгрузки ch_search_*.csv. В старых дампах
        выгрузки выдачи нет - пусто, а не ошибка."""
        files = sorted(self.data_dir.glob("ch_search_*.csv"))
        if not files:
            return schema.empty(schema.SEARCH_SNAPSHOTS)
        s = pd.read_csv(files[-1], na_values=["\\N"],
                        usecols=["run_at", "set_id", "stratum_id", "sku"],
                        dtype={"set_id": str, "stratum_id": str, "sku": str})
        s = s[s["set_id"] == str(set_id)].copy()
        s["run_at"] = pd.to_datetime(s["run_at"], errors="coerce")
        if date_from is not None:
            s = s[s["run_at"] >= date_from]
        return schema.conform(s, schema.SEARCH_SNAPSHOTS)

    # ---------- 4а. Рекомендации по закупкам ----------
    def get_prod_specs_candidates(self, set_id: str) -> pd.DataFrame:
        """Карточки сета, пригодные для анализа: активные, открытое членство в страте сета,
        есть адрес фото и полный набор. Дамп до V21 (нет колонок) - пусто."""
        card = self._raw["card"]
        sm = self._stratum_card
        if sm is None or "image_url" not in card.columns or "content_txt" not in card.columns:
            return schema.empty(schema.PROD_SPECS_CANDIDATES)
        strata_ids = set(self.get_strata(set_id)["stratum_id"])
        members = sm[sm["stratum_id"].isin(strata_ids) & sm["removed_at"].isna()][
            ["card_id", "stratum_id"]]
        c = (card.rename(columns={"id": "card_id"})
             .drop(columns=["stratum_id"], errors="ignore")
             .merge(members, on="card_id", how="inner"))
        suitable = ((c["status"] == "active") & c["image_url"].notna() & (c["image_url"] != "")
                    & c["content_txt"].notna())
        return schema.conform(c[suitable], schema.PROD_SPECS_CANDIDATES)

    def get_search_ranking(self, set_id: str, date_from: datetime) -> pd.DataFrame:
        """В скольких снимках выдачи сета с date_from встретилась карточка в страте и её
        средняя позиция - из свежей выгрузки ch_search_*.csv; выгрузки нет - пусто."""
        files = sorted(self.data_dir.glob("ch_search_*.csv"))
        if not files:
            return schema.empty(schema.SEARCH_RANKING)
        s = pd.read_csv(files[-1], na_values=["\\N"],
                        usecols=["run_at", "set_id", "stratum_id", "sku", "position"],
                        dtype={"set_id": str, "stratum_id": str, "sku": str})
        s = s[s["set_id"] == str(set_id)].copy()
        s["run_at"] = pd.to_datetime(s["run_at"], errors="coerce")
        s = s[s["run_at"] >= date_from]
        if s.empty:
            return schema.empty(schema.SEARCH_RANKING)
        ranking = (s.groupby(["stratum_id", "sku"])
                   .agg(appearances=("run_at", "nunique"), mean_position=("position", "mean"))
                   .reset_index())
        return schema.conform(ranking, schema.SEARCH_RANKING)

    def get_reviews(self, skus: list[str]) -> pd.DataFrame:
        """Число отзывов по последнему замеру каждого sku - из ch_measurement_*.csv."""
        wanted = {str(s) for s in skus}
        m = pd.read_csv(self._latest("ch_measurement_*.csv"), na_values=["\\N"],
                        usecols=["sku", "parsed_at", "reviews_count"], dtype={"sku": str})
        m = m[m["sku"].isin(wanted)].copy()
        if m.empty:
            return schema.empty(schema.REVIEWS)
        m["parsed_at"] = pd.to_datetime(m["parsed_at"], errors="coerce")
        m = m.sort_values("parsed_at").drop_duplicates("sku", keep="last")
        return schema.conform(m, schema.REVIEWS)

    def get_prod_specs_cards(self, card_ids: list[str]) -> pd.DataFrame:
        """Признаки карточек от нейросети из дампа (таблица prod_specs_card, V22 ядра).
        Дамп снят до V22 - пусто, а не ошибка."""
        if not has_copy_block(self._dump, "prod_specs_card"):
            return self._prod_specs_cards_from_file(card_ids)
        t = parse_copy_block(self._dump, "prod_specs_card")
        t = t[t["card_id"].isin(set(card_ids))].copy()
        t["attrs"] = t["attrs"].apply(lambda a: json.loads(unescape_copy(a)))
        return schema.conform(t, schema.PROD_SPECS_CARDS)

    def _prod_specs_cards_from_file(self, card_ids: list[str]) -> pd.DataFrame:
        """Дамп снят до V22: признаки из свежего файла prod_specs_card_*.jsonl (выгрузка
        настоящего прогона, по строке на карточку); файла нет - пусто."""
        files = sorted(self.data_dir.glob("prod_specs_card_*.jsonl"))
        if not files:
            return schema.empty(schema.PROD_SPECS_CARDS)
        wanted = set(card_ids)
        rows = []
        with files[-1].open(encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                if str(r["card_id"]) in wanted:
                    rows.append({"card_id": str(r["card_id"]), "prompt_version": r["prompt_version"],
                                 "attrs": r["attrs"]})
        if not rows:
            return schema.empty(schema.PROD_SPECS_CARDS)
        return schema.conform(pd.DataFrame(rows), schema.PROD_SPECS_CARDS)

    # ---------- 5. Ниши ----------
    @cached_property
    def _raw_niches(self) -> dict[str, pd.DataFrame] | None:
        """Таблицы ниш. None - дамп снят до миграций ниш (V7-V11), таблиц в нём нет."""
        tables = ("niche", "niche_card", "niche_candidate")
        if not all(has_copy_block(self._dump, t) for t in tables):
            return None
        return {t: parse_copy_block(self._dump, t) for t in tables}

    def get_niches(self) -> pd.DataFrame:
        raw = self._raw_niches
        if raw is None:
            return schema.empty(schema.NICHES)
        n = raw["niche"].copy()
        for ref in ("marketplace", "geo", "category"):
            titles = self._raw[ref].set_index("id")["title"]
            n[ref] = n[f"{ref}_id"].map(titles)
        return schema.conform(n.rename(columns={"external_id": "niche_id"}), schema.NICHES)

    def get_query_groups(self) -> pd.DataFrame:
        if not has_copy_block(self._dump, "query_group"):
            return schema.empty(schema.QUERY_GROUPS)       # дамп снят до V24 ядра
        g = parse_copy_block(self._dump, "query_group").copy()
        for ref in ("marketplace", "geo", "category"):
            titles = self._raw[ref].set_index("id")["title"]
            g[ref] = g[f"{ref}_id"].map(titles)
        return schema.conform(g.rename(columns={"external_id": "group_id"}), schema.QUERY_GROUPS)

    def get_query_group_cards(self, group_id: str) -> pd.DataFrame:
        if not (has_copy_block(self._dump, "query_group")
                and has_copy_block(self._dump, "query_group_card")):
            return schema.empty(schema.QUERY_GROUP_CARDS)  # дамп снят до V24 ядра
        groups = parse_copy_block(self._dump, "query_group")
        core_ids = groups.loc[groups["external_id"] == group_id, "id"]
        if core_ids.empty:
            return schema.empty(schema.QUERY_GROUP_CARDS)
        members = parse_copy_block(self._dump, "query_group_card")
        members = members.loc[members["group_id"] == core_ids.iloc[0],
                              ["card_id", "state", "added_at"]]
        cards = self._raw["card"].rename(columns={"id": "card_id"})[
            ["card_id", "sku", "name", "url"]]
        c = members.merge(cards, on="card_id", how="inner")
        c["group_id"] = group_id
        return schema.conform(c, schema.QUERY_GROUP_CARDS)

    def get_niche_cards(self, niche_id: str) -> pd.DataFrame:
        raw = self._raw_niches
        if raw is None:
            return schema.empty(schema.NICHE_CARDS)
        n = raw["niche"]
        core_ids = n.loc[n["external_id"] == niche_id, "id"]
        if core_ids.empty:
            return schema.empty(schema.NICHE_CARDS)
        core_id = core_ids.iloc[0]

        members = raw["niche_card"]
        members = members.loc[members["niche_id"] == core_id, ["card_id", "added_at"]]
        # у card своя колонка niche_id (ниша-создатель) - к составу ниши она не относится;
        # страта карточки - открытое членство (V19) или card.stratum_id (дамп до V19)
        cards = self._raw["card"].rename(columns={"id": "card_id"}).drop(columns=["niche_id"])
        cards["stratum_id"] = self._open_stratum_of(cards["card_id"]).values
        cand = raw["niche_candidate"]
        # по card_id: у подставленного размера sku кандидата - исходной карточки,
        # card_id - карточки нужного размера, которая в нише
        cand = cand.loc[cand["niche_id"] == core_id, ["card_id", "similarity"]]

        c = members.merge(cards, on="card_id", how="inner").merge(cand, on="card_id", how="left")
        c["niche_id"] = niche_id
        return schema.conform(c, schema.NICHE_CARDS)