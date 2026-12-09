# ---------- Группы по запросам: разбор таблицы (CSV и ручной ввод), поисковый запрос ----------
import csv
import io
import re

# Колонки таблицы: уровни 2-4 дерева категорий маркетплейса
HEADERS = ("2 уровень УТ", "3 уровень УТ", "4 уровень УТ")
# Пример строки в шаблоне
TEMPLATE_EXAMPLE = ("Платья и сарафаны", "Платья", "Школьные")

MAX_CELL_LENGTH = 256
MAX_ERRORS_SHOWN = 20

Row = tuple[str, str, str]   # (уровень 2, уровень 3, уровень 4)


class TableError(Exception):
    """Таблица не принята. errors - причины по строкам; в базу не попадает ничего."""

    def __init__(self, errors: list[str]) -> None:
        shown = errors[:MAX_ERRORS_SHOWN]
        if len(errors) > MAX_ERRORS_SHOWN:
            shown.append(f"... и ещё ошибок: {len(errors) - MAX_ERRORS_SHOWN}")
        self.errors = shown
        super().__init__("\n".join(shown))


def _cell(value: str | None) -> str:
    """Пробелы по краям и повторные пробелы внутри убираем."""
    return " ".join((value or "").split())


def build_query(level3: str, level4: str) -> str:
    """Поисковый запрос группы: 4-й уровень + 3-й через пробел. Повторы слов убираются
    (без учёта регистра), остаётся первое вхождение: «Платья нарядные» + «Платья»
    дают «Платья нарядные», а не «Платья нарядные Платья»."""
    seen: set[str] = set()

    def keep_first(match: re.Match) -> str:
        word = match.group(0).casefold()
        if word in seen:
            return ""
        seen.add(word)
        return match.group(0)

    text = re.sub(r"[\w-]+", keep_first, f"{level4} {level3}")
    return re.sub(r"\s+", " ", text).strip()


def row_key(row: Row) -> tuple[str, str, str]:
    """Ключ дубля: совпадение трёх колонок без учёта регистра."""
    return tuple(c.casefold() for c in row)


def dedupe(rows: list[Row]) -> tuple[list[Row], int]:
    """Строки без повторов (первая остаётся) и сколько повторов выброшено."""
    seen: set[tuple[str, str, str]] = set()
    unique: list[Row] = []
    for row in rows:
        key = row_key(row)
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique, len(rows) - len(unique)


def _check(values: list[str], label: str, errors: list[str]) -> Row | None:
    """Проверка одной строки: три непустые ячейки не длиннее предела."""
    cells = [_cell(v) for v in values]
    bad = False
    for header, value in zip(HEADERS, cells):
        if not value:
            errors.append(f"{label}: не заполнено «{header}»")
            bad = True
        elif len(value) > MAX_CELL_LENGTH:
            errors.append(f"{label}: в «{header}» больше {MAX_CELL_LENGTH} символов")
            bad = True
    return None if bad else (cells[0], cells[1], cells[2])


def clean_rows(raw_rows: list[tuple[str, str, str]]) -> list[Row]:
    """Ручной ввод: проверить строки таблицы. Номера в сообщениях - как у пользователя в списке."""
    errors: list[str] = []
    rows: list[Row] = []
    for number, values in enumerate(raw_rows, start=1):
        row = _check(list(values), f"Строка {number}", errors)
        if row is not None:
            rows.append(row)
    if errors:
        raise TableError(errors)
    if not rows:
        raise TableError(["В таблице нет строк"])
    return rows


def _decode(raw: bytes) -> str:
    """Файл из Excel бывает в utf-8 (с меткой BOM или без) и в cp1251."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace")


def _delimiter(first_line: str) -> str:
    """Excel с русскими настройками сохраняет с «;», остальные - с запятой или табом."""
    if ";" in first_line:
        return ";"
    if "\t" in first_line:
        return "\t"
    return ","


# .xlsx - это zip-архив, старый .xls - контейнер OLE
_EXCEL_SIGNATURES = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0")


def parse_csv(raw: bytes) -> list[Row]:
    """CSV по шаблону: заголовок «2 уровень УТ; 3 уровень УТ; 4 уровень УТ» (порядок колонок любой,
    других колонок быть не должно), дальше строки. Пустые строки пропускаются.
    Любая ошибка - TableError, таблица не принимается целиком."""
    if raw.startswith(_EXCEL_SIGNATURES):
        raise TableError(["Это файл Excel, а нужен CSV. В Excel: Файл → Сохранить как → "
                          "«CSV UTF-8». Или скачайте шаблон и заполните его"])
    text = _decode(raw)
    # Excel для Mac («CSV Macintosh») разделяет строки одним «\r» - csv такое не читает
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise TableError(["Файл пустой"])
    first_line = next(line for line in text.splitlines() if line.strip())
    reader = csv.reader(io.StringIO(text.lstrip("\r\n")), delimiter=_delimiter(first_line))

    header = [_cell(h) for h in next(reader)]
    while header and not header[-1]:       # Excel дописывает пустые колонки «;;»
        header.pop()
    expected = {h.casefold(): i for i, h in enumerate(HEADERS)}
    found = [h.casefold() for h in header]
    if sorted(found) != sorted(expected):
        raise TableError([
            "Файл не по шаблону. Первая строка должна содержать колонки: "
            + ", ".join(f"«{h}»" for h in HEADERS)
            + ". В файле: " + (", ".join(f"«{h}»" for h in header) or "пусто")])
    position = {name: found.index(name) for name in expected}   # название -> номер колонки

    errors: list[str] = []
    rows: list[Row] = []
    for line_number, cells in enumerate(reader, start=2):
        if not any(_cell(c) for c in cells):
            continue
        extra = [c for c in cells[len(header):] if _cell(c)]
        if extra:
            errors.append(f"Строка {line_number}: лишние значения справа от таблицы")
            continue
        values = [cells[position[h.casefold()]] if position[h.casefold()] < len(cells) else ""
                  for h in HEADERS]
        row = _check(values, f"Строка {line_number}", errors)
        if row is not None:
            rows.append(row)
    if errors:
        raise TableError(errors)
    if not rows:
        raise TableError(["В файле нет строк с данными"])
    return rows


def template_csv() -> str:
    """Шаблон для скачивания: заголовок и строка-пример. Метка BOM - чтобы Excel
    открыл кириллицу правильно, «;» - разделитель Excel с русскими настройками.
    Строку-пример пользователь заменяет своими данными."""
    return "\ufeff" + ";".join(HEADERS) + "\r\n" + ";".join(TEMPLATE_EXAMPLE) + "\r\n"