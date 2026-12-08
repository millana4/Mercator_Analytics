# ---------- Группы по запросам: разбор таблицы и поисковый запрос ----------
import pytest

from app.query_groups import parsing
from app.query_groups.parsing import TableError

HEADER = "Уровень 2;Уровень 3;Уровень 4"


def _csv(*lines: str, header: str = HEADER) -> bytes:
    return "\n".join([header, *lines]).encode("utf-8")


# ---------- 1. Поисковый запрос ----------
def test_query_is_level4_then_level3():
    assert parsing.build_query("Платья", "Школьные") == "Школьные Платья"


def test_query_drops_repeated_words_keeping_first():
    assert parsing.build_query("Платья", "Платья нарядные") == "Платья нарядные"


def test_query_repeat_check_ignores_case_and_keeps_hyphenated_words():
    assert parsing.build_query("платья", "Кроп-топ Платья") == "Кроп-топ Платья"


def test_query_collapses_spaces():
    assert parsing.build_query("  Платья ", " Школьные  ") == "Школьные Платья"


# ---------- 2. CSV ----------
def test_template_parses_to_its_example_row():
    assert parsing.parse_csv(parsing.template_csv().encode("utf-8")) == [parsing.TEMPLATE_EXAMPLE]


@pytest.mark.parametrize("delimiter", [";", ",", "\t"])
def test_delimiters(delimiter):
    raw = f"Уровень 2{delimiter}Уровень 3{delimiter}Уровень 4\nА{delimiter}Б{delimiter}В\n"
    assert parsing.parse_csv(raw.encode("utf-8")) == [("А", "Б", "В")]


def test_cp1251_file_from_excel():
    assert parsing.parse_csv(_csv("А;Б;В").decode("utf-8").encode("cp1251")) == [("А", "Б", "В")]


def test_columns_in_any_order_and_empty_columns_at_the_end():
    raw = _csv("В;А;Б;;", header="Уровень 4;Уровень 2;Уровень 3;;")
    assert parsing.parse_csv(raw) == [("А", "Б", "В")]


def test_header_case_and_spaces_do_not_matter():
    assert parsing.parse_csv(_csv("А;Б;В", header=" уровень 2 ;УРОВЕНЬ 3;Уровень  4")) == [
        ("А", "Б", "В")]


def test_blank_rows_are_skipped_and_cells_are_trimmed():
    assert parsing.parse_csv(_csv("  А ;Б;  В", ";;", "", "Г;Д;Е")) == [
        ("А", "Б", "В"), ("Г", "Д", "Е")]


@pytest.mark.parametrize("raw", [b"", b"   \n", "Уровень 2;Уровень 3;Уровень 4\n".encode()])
def test_empty_file_is_rejected(raw):
    with pytest.raises(TableError):
        parsing.parse_csv(raw)


def test_wrong_header_is_rejected_with_expected_columns():
    with pytest.raises(TableError) as e:
        parsing.parse_csv("Категория;Подкатегория\nА;Б\n".encode())
    assert "не по шаблону" in str(e.value) and "«Уровень 4»" in str(e.value)


def test_extra_column_in_header_is_rejected():
    with pytest.raises(TableError):
        parsing.parse_csv(_csv("А;Б;В;Г", header=HEADER + ";Уровень 5"))


def test_row_errors_name_the_line_and_column():
    with pytest.raises(TableError) as e:
        parsing.parse_csv(_csv("А;;В", "А;Б"))
    assert e.value.errors == ["Строка 2: не заполнено «Уровень 3»",
                              "Строка 3: не заполнено «Уровень 4»"]


def test_value_right_of_the_table_is_an_error():
    with pytest.raises(TableError) as e:
        parsing.parse_csv(_csv("А;Б;В;Г"))
    assert "Строка 2" in str(e.value)


def test_too_long_cell_is_rejected():
    with pytest.raises(TableError) as e:
        parsing.parse_csv(_csv("А;Б;" + "я" * 257))
    assert "больше 256" in str(e.value)


def test_error_list_is_cut_but_counts_the_rest():
    lines = [";Б;В"] * 25
    with pytest.raises(TableError) as e:
        parsing.parse_csv(_csv(*lines))
    assert len(e.value.errors) == 21 and "ещё ошибок: 5" in e.value.errors[-1]


# ---------- 3. Ручной ввод и повторы ----------
def test_clean_rows_trims_and_checks():
    assert parsing.clean_rows([(" А ", "Б", "В")]) == [("А", "Б", "В")]
    with pytest.raises(TableError) as e:
        parsing.clean_rows([("А", "Б", "В"), ("А", " ", "В")])
    assert e.value.errors == ["Строка 2: не заполнено «Уровень 3»"]


def test_dedupe_by_three_columns_ignores_case_and_counts_repeats():
    rows = [("А", "Б", "В"), ("а", "б", "в"), ("А", "Б", "Г"), ("А", "Б", "В")]
    assert parsing.dedupe(rows) == ([("А", "Б", "В"), ("А", "Б", "Г")], 2)
    