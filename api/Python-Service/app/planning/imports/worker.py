"""The parsing process: the file on standard input, one JSON answer on standard output. ``planning/imports/reader.py``
starts it with limits and without the service's secrets."""
from __future__ import annotations

import json
import sys

from planning.imports.errors import UnreadableRoadmap


def parse(kind: str, data: bytes, options: dict) -> dict:
    from planning.imports import documents, sheets, tables

    if kind in ("xlsx", "csv"):
        found = sheets.read_xlsx(data) if kind == "xlsx" else sheets.read_csv(data)
        found = [sheet for sheet in found if any(any(row) for row in sheet["rows"])]
        if not found:
            raise UnreadableRoadmap("The file has no rows. Upload a file with one row per roadmap item.")
        names = [sheet["name"] for sheet in found]
        layout = options.get("layout") or {}
        known = {name: field for name, field in (layout.get("columns") or {}).items() if field is None or field in tables.FIELDS}
        wanted = next((name for name in (options.get("sheet"), layout.get("sheet")) if name in names), None)
        if wanted is not None:
            chosen = found[names.index(wanted)]
        else:  # the sheet whose header names most of what a roadmap has
            chosen = max(found, key=lambda sheet: len(tables.guess_mapping(sheet["rows"][tables.find_header(sheet["rows"], known) or 0], known)))
        rows = chosen["rows"]
        header = tables.find_header(rows, known)
        if header is None:
            raise UnreadableRoadmap("The sheet has no table. Put the column titles in one row, then upload it again.")
        width = len(rows[header])
        given = options.get("mapping")
        mapping = ({field: column for field, column in given.items() if field in tables.FIELDS and column < width}
                   if given else tables.guess_mapping(rows[header], known))
        items, warnings = tables.items_from(rows, header, mapping) if "title" in mapping else ([], [])
        if "title" not in mapping:
            warnings = ["Choose the column that holds the title of each item."]
        fields = {column: field for field, column in mapping.items()}
        columns = [{"index": index, "name": name or f"Column {index + 1}", "field": fields.get(index),
                    "sample": next((row[index] for row in rows[header + 1:] if row[index]), "")[:80]}
                   for index, name in enumerate(rows[header]) if name or any(row[index] for row in rows[header + 1:])]
        return {"items": items, "warnings": warnings, "sheets": names, "sheet": chosen["name"], "columns": columns, "passages": []}
    if kind == "docx":
        blocks = documents.read_docx(data)
    elif kind == "pdf":
        blocks = documents.read_pdf(data)
    else:
        text = sheets.decode(data)
        blocks = documents.read_markdown(text) if kind == "md" else documents.read_text(text)
    if not blocks:
        raise UnreadableRoadmap("The file has no text. Upload a file with one entry per roadmap item.")
    items, warnings = documents.items_from(blocks)
    if kind == "pdf":
        warnings.insert(0, "Tables in a PDF lose their columns. If items look mixed up, upload the document it was made from.")
    return {"items": items, "warnings": warnings, "sheets": [], "sheet": "", "columns": [], "passages": documents.passages_from(blocks)}


def main() -> None:
    try:
        answer = parse(sys.argv[1], sys.stdin.buffer.read(), json.loads(sys.argv[2]))
    except UnreadableRoadmap as exc:
        answer = {"error": str(exc)}
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main()
