"""Roadmap files built by hand, a store with a small roadmap, and evidence without Check-ins."""
from __future__ import annotations

import io
import zipfile

from planning import roadmaps
from planning.store import PlanningStore

_S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def archive(parts: dict[str, str | bytes]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in parts.items():
            target.writestr(name, content)
    return data.getvalue()


def xlsx(rows: list[list[str]], *, merged: str = "", extra: dict | None = None) -> bytes:
    """A cell is raw XML, or text that becomes an inline string."""
    def cell(row: int, column: int, value: str) -> str:
        place = f"{chr(65 + column)}{row}"
        return value.replace("<c", f'<c r="{place}"', 1) if value.startswith("<c") else (
            f'<c r="{place}" t="inlineStr"><is><t>{value}</t></is></c>' if value else "")
    body = "".join(f'<row r="{row}">{"".join(cell(row, column, value) for column, value in enumerate(values))}</row>'
                   for row, values in enumerate(rows, start=1))
    return archive({
        "xl/workbook.xml": f'<workbook {_S}><sheets><sheet name="Secret" sheetId="2" state="hidden" r:id="rId2"/>'
                           '<sheet name="Roadmap" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>',
        "xl/sharedStrings.xml": f"<sst {_S}><si><r><t>Shared </t></r><r><t>title</t></r></si></sst>",
        "xl/styles.xml": f'<styleSheet {_S}><numFmts><numFmt numFmtId="170" formatCode="dd\\-mmm\\-yy"/></numFmts>'
                         '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="170"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f"<worksheet {_S}><sheetData>{body}</sheetData>{merged}</worksheet>",
        "xl/worksheets/sheet2.xml": f'<worksheet {_S}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Hidden</t></is></c></row></sheetData></worksheet>',
        **(extra or {})})


def docx(*blocks: str, extra: dict | None = None) -> bytes:
    return archive({
        "word/styles.xml": f'<w:styles {_W}><w:style w:styleId="Kop1"><w:name w:val="heading 1"/></w:style>'
                           '<w:style w:styleId="Kop2"><w:name w:val="heading 2"/></w:style></w:styles>',
        "word/document.xml": f"<w:document {_W}><w:body>{''.join(blocks)}</w:body></w:document>", **(extra or {})})


def p(text: str, style: str = "", level: int | None = None) -> str:
    properties = (f'<w:pStyle w:val="{style}"/>' if style else "") + (f'<w:numPr><w:ilvl w:val="{level}"/></w:numPr>' if level is not None else "")
    return f"<w:p><w:pPr>{properties}</w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"


def item(title: str, **fields) -> dict:
    return {"title": title, "status": "todo"} | fields


def seeded(path, *items: dict, project: str = "shop") -> PlanningStore:
    store = PlanningStore(path)
    if items:
        roadmaps.apply(store, project, list(items), roadmap_id=None, version=0, name="2027", filename="roadmap.csv", actor="olga")
    return store


def no_evidence(_project: str) -> dict:
    return {"items": [], "coverage": {}}


def item_ids(store: PlanningStore, project: str = "shop") -> dict[str, str]:
    return {row["title"]: f"item:{row['item_id']}" for row in store.rows("planning_items", project)}
