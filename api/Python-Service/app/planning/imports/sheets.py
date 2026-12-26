"""Tables from .xlsx and .csv: rows of text, with dates as YYYY-MM-DD."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta

from planning.imports.errors import UnreadableRoadmap
from planning.imports.office import Office

MAX_ROWS = 5_000
MAX_COLUMNS = 60
MAX_SHEETS = 30
MAX_CELL = 2_000
_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_DATE_FORMATS = {*range(14, 23), *range(27, 37), 45, 46, 47, *range(50, 59)}
_CELL = re.compile(r"([A-Z]{1,3})(\d{1,7})")


def clean(value: str) -> str:
    return " ".join(value.split())[:MAX_CELL]


def _column(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number - 1


def _is_date_format(code: str) -> bool:
    bare = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code.lower())
    return bool(re.search(r"[yd]|mmm", bare))


def _date_styles(office: Office) -> set[int]:
    root = office.xml("xl/styles.xml")
    if root is None:
        return set()
    custom = {int(row.get("numFmtId", "0")) for row in root.iter(f"{_M}numFmt") if _is_date_format(row.get("formatCode", ""))}
    formats = root.find(f"{_M}cellXfs")
    return {index for index, row in enumerate(formats if formats is not None else [])
            if int(row.get("numFmtId", "0")) in _DATE_FORMATS | custom}


def _number(raw: str, is_date: bool, epoch: date) -> str:
    try:
        value = float(raw)
    except ValueError:
        return clean(raw)
    if is_date and 1 <= value < 200_000:
        return (epoch + timedelta(days=int(value))).isoformat()
    return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.10g}"


def _text(node) -> str:
    """Rich text without phonetic hints."""
    if node is None:
        return ""
    parts = [run.text or "" for run in node.findall(f"{_M}t")]
    parts += [run.findtext(f"{_M}t") or "" for run in node.findall(f"{_M}r")]
    return clean("".join(parts))


def read_xlsx(data: bytes) -> list[dict]:
    """The visible sheets as ``{"name", "rows"}``. A formula shows the value its program saved with it."""
    main = "xl/workbook.xml"
    office = Office(data, main)
    book, parts = office.xml(main), office.targets(main)
    strings = office.xml("xl/sharedStrings.xml")
    shared = [_text(row) for row in strings] if strings is not None else []
    dates = _date_styles(office)
    properties = book.find(f"{_M}workbookPr")
    epoch = date(1904, 1, 1) if properties is not None and properties.get("date1904") in ("1", "true") else date(1899, 12, 30)
    sheets = []
    for sheet in list(book.iter(f"{_M}sheet"))[:MAX_SHEETS]:
        if sheet.get("state", "visible") != "visible":
            continue
        root = office.xml(parts.get(sheet.get(f"{_R}id", ""), ""))
        if root is not None:
            sheets.append({"name": clean(sheet.get("name", "Sheet")), "rows": _rows(root, shared, dates, epoch)})
    return sheets


def _rows(root, shared: list[str], dates: set[int], epoch: date) -> list[list[str]]:
    cells: dict[tuple[int, int], str] = {}
    height = width = 0
    row_number = -1
    for row in root.iter(f"{_M}row"):
        row_number = int(row.get("r", row_number + 2)) - 1
        if row_number >= MAX_ROWS:
            break
        position = -1
        for cell in row.findall(f"{_M}c"):
            place = _CELL.fullmatch(cell.get("r", ""))
            position = _column(place[1]) if place else position + 1
            if position >= MAX_COLUMNS:
                break
            kind, raw = cell.get("t", "n"), cell.findtext(f"{_M}v") or ""
            if kind == "s":
                value = shared[int(raw)] if raw.isdigit() and int(raw) < len(shared) else ""
            elif kind == "inlineStr":
                value = _text(cell.find(f"{_M}is"))
            elif kind == "b":
                value = "yes" if raw == "1" else "no"
            elif kind == "e":
                value = ""
            elif kind == "d":
                value = raw[:10]
            elif kind == "str":
                value = clean(raw)
            else:
                value = _number(raw, int(cell.get("s", "0")) in dates, epoch) if raw else ""
            if value:
                cells[row_number, position] = value
                height, width = max(height, row_number + 1), max(width, position + 1)
    for merged in root.iter(f"{_M}mergeCell"):  # a goal written once beside several rows belongs to each of them
        ends = _CELL.findall(merged.get("ref", ""))
        if len(ends) == 2 and ends[0][0] == ends[1][0]:
            column, first = _column(ends[0][0]), int(ends[0][1]) - 1
            for line in range(first + 1, min(int(ends[1][1]), height)):
                if (first, column) in cells:
                    cells.setdefault((line, column), cells[first, column])
    return [[cells.get((line, column), "") for column in range(width)] for line in range(height)]


def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", "cp1252"]
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    raise UnreadableRoadmap("The file is not plain text. Save it as UTF-8 text or CSV, then upload it again.")


def read_csv(data: bytes) -> list[dict]:
    text = decode(data)
    sample = text[:20_000]
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    csv.field_size_limit(1_000_000)
    rows: list[list[str]] = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), dialect):
            rows.append([clean(value) for value in row[:MAX_COLUMNS]])
            if len(rows) >= MAX_ROWS:
                break
    except csv.Error as exc:
        raise UnreadableRoadmap("The CSV file could not be read. Export it again, then upload the new copy.") from exc
    width = max((len(row) for row in rows), default=0)
    return [{"name": "", "rows": [row + [""] * (width - len(row)) for row in rows]}]


