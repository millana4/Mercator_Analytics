# ---------- Группы по запросам: разбор таблицы и поисковый запрос ----------
import pytest

from app.query_groups import parsing
from app.query_groups.parsing import TableError

HEADER = "2 уровень УТ;3 уровень УТ;4 уровень УТ"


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
    raw = f"2 уровень УТ{delimiter}3 уровень УТ{delimiter}4 уровень УТ\nА{delimiter}Б{delimiter}В\n"
    assert parsing.parse_csv(raw.encode("utf-8")) == [("А", "Б", "В")]


def test_cp1251_file_from_excel():
    assert parsing.parse_csv(_csv("А;Б;В").decode("utf-8").encode("cp1251")) == [("А", "Б", "В")]


def test_columns_in_any_order_and_empty_columns_at_the_end():
    raw = _csv("В;А;Б;;", header="4 уровень УТ;2 уровень УТ;3 уровень УТ;;")
    assert parsing.parse_csv(raw) == [("А", "Б", "В")]


@pytest.mark.parametrize("newline", ["\r\n", "\r", "\n"])
def test_line_endings_windows_old_mac_and_unix(newline):
    raw = newline.join([HEADER, "Платья;Школьные;Нарядные", "Блузы;Школьные;Белые"]).encode("utf-8")
    assert len(parsing.parse_csv(raw)) == 2


@pytest.mark.parametrize("raw", [b"PK\x03\x04\x14\x00rest", b"\xd0\xcf\x11\xe0\xa1\xb1rest"])
def test_excel_file_gets_a_clear_message(raw):
    with pytest.raises(TableError) as e:
        parsing.parse_csv(raw)
    assert "CSV" in e.value.errors[0] and "PK" not in e.value.errors[0]


def test_header_case_and_spaces_do_not_matter():
    assert parsing.parse_csv(_csv("А;Б;В", header=" 2 уровень ут ;3 УРОВЕНЬ УТ;4  Уровень  УТ")) == [
        ("А", "Б", "В")]


def test_blank_rows_are_skipped_and_cells_are_trimmed():
    assert parsing.parse_csv(_csv("  А ;Б;  В", ";;", "", "Г;Д;Е")) == [
        ("А", "Б", "В"), ("Г", "Д", "Е")]


@pytest.mark.parametrize("raw", [b"", b"   \n", "2 уровень УТ;3 уровень УТ;4 уровень УТ\n".encode()])
def test_empty_file_is_rejected(raw):
    with pytest.raises(TableError):
        parsing.parse_csv(raw)


def test_wrong_header_is_rejected_with_expected_columns():
    with pytest.raises(TableError) as e:
        parsing.parse_csv("Категория;Подкатегория\nА;Б\n".encode())
    assert "не по шаблону" in str(e.value) and "«4 уровень УТ»" in str(e.value)


def test_extra_column_in_header_is_rejected():
    with pytest.raises(TableError):
        parsing.parse_csv(_csv("А;Б;В;Г", header=HEADER + ";Уровень 5"))


def test_row_errors_name_the_line_and_column():
    with pytest.raises(TableError) as e:
        parsing.parse_csv(_csv("А;;В", "А;Б"))
    assert e.value.errors == ["Строка 2: не заполнено «3 уровень УТ»",
                              "Строка 3: не заполнено «4 уровень УТ»"]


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
    assert e.value.errors == ["Строка 2: не заполнено «3 уровень УТ»"]


def test_dedupe_by_three_columns_ignores_case_and_counts_repeats():
    rows = [("А", "Б", "В"), ("а", "б", "в"), ("А", "Б", "Г"), ("А", "Б", "В")]
    assert parsing.dedupe(rows) == ([("А", "Б", "В"), ("А", "Б", "Г")], 2)
    