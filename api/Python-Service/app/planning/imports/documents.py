"""Turns .docx, .md, .txt and .pdf into blocks, and blocks into items.

A block is a heading, a list entry, a paragraph or a table. Code finds items in lists and tables, or in the headings of
a document without them. Running text stays as passages, which only the model reads, and only with the project's consent.
"""
from __future__ import annotations

import io
import re

from planning import values
from planning.imports import tables
from planning.imports.errors import UnreadableRoadmap
from planning.imports.office import Office
from planning.imports.sheets import clean, decode

MAX_BLOCKS = 10_000
MAX_PASSAGES = 200
MAX_PDF_PAGES = 200
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_BULLET = re.compile(r"^\s*(?:[•●◦▪‣·*–—-]|\(?\d{1,3}[.)]|\[[ xX]\])\s+(?=\S)")


def heading(level: int, text: str) -> dict:
    return {"kind": "heading", "level": level, "text": clean(text)}


def entry(level: int, text: str) -> dict:
    return {"kind": "entry", "level": level, "text": clean(text)}


def paragraph(text: str) -> dict:
    return {"kind": "text", "text": clean(text)}


def table(rows: list[list[str]]) -> dict:
    return {"kind": "table", "rows": rows[:tables.MAX_ITEMS + 20]}


# ---- readers ---------------------------------------------------------------------------------------------------------

def read_docx(data: bytes) -> list[dict]:
    office = Office(data, "word/document.xml")
    styles = office.xml("word/styles.xml")
    levels = {}
    for style in styles.iter(f"{_W}style") if styles is not None else []:
        # The name stays English in every language of Word; the id does not.
        name = style.find(f"{_W}name")
        if name is not None and (match := re.fullmatch(r"heading (\d)", name.get(f"{_W}val", "").lower())):
            levels[style.get(f"{_W}styleId", "")] = int(match[1])
    body = office.xml("word/document.xml").find(f"{_W}body")
    blocks: list[dict] = []
    for node in body if body is not None else []:
        if node.tag == f"{_W}tbl":
            blocks.append(table([[clean(" ".join(_words(cell))) for cell in row.findall(f"{_W}tc")] for row in node.findall(f"{_W}tr")]))
        elif node.tag == f"{_W}p" and (text := clean("".join(_words(node)))):
            style, numbering = node.find(f"{_W}pPr/{_W}pStyle"), node.find(f"{_W}pPr/{_W}numPr")
            level = levels.get(style.get(f"{_W}val", "")) if style is not None else None
            if level:
                blocks.append(heading(level, text))
            elif numbering is not None:
                depth = numbering.find(f"{_W}ilvl")
                blocks.append(entry(int(depth.get(f"{_W}val", "0")) if depth is not None else 0, text))
            else:
                blocks.append(_line(text))
        if len(blocks) >= MAX_BLOCKS:
            break
    return blocks


def _words(node) -> list[str]:
    """Visible text: deleted tracked changes are ``delText`` and stay out."""
    return [(" " if part.tag in (f"{_W}tab", f"{_W}br") else part.text or "") for part in node.iter()
            if part.tag in (f"{_W}t", f"{_W}tab", f"{_W}br")]


def _line(text: str) -> dict:
    """A paragraph that someone typed as a list entry is one."""
    marker = _BULLET.match(text)
    if not marker:
        return paragraph(text)
    done = "[x] " if "[x]" in marker[0].lower() else ""
    return entry(0, done + text[marker.end():])


def read_markdown(text: str) -> list[dict]:
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("commonmark", {"maxNesting": 30}).enable("table").parse(text)
    blocks: list[dict] = []
    depth, in_item, rows = -1, False, None
    for index, token in enumerate(tokens):
        if token.type in ("bullet_list_open", "ordered_list_open"):
            depth += 1
        elif token.type in ("bullet_list_close", "ordered_list_close"):
            depth -= 1
        elif token.type == "list_item_open":
            in_item = True
        elif token.type == "table_open":
            rows = []
        elif token.type == "table_close":
            blocks.append(table(rows or []))
            rows = None
        elif token.type == "tr_open" and rows is not None:
            rows.append([])
        elif token.type == "inline":
            words = _plain(token)
            if rows is not None:
                rows[-1].append(clean(words))
            elif tokens[index - 1].type == "heading_open":
                blocks.append(heading(int(tokens[index - 1].tag[1]), words))
            elif depth >= 0 and in_item:
                blocks.append(entry(depth, words))
                in_item = False
            elif words.strip():
                blocks.append(paragraph(words))
        if len(blocks) >= MAX_BLOCKS:
            break
    return blocks


def _plain(token) -> str:
    """Text without marks. A link to an issue keeps its key when its text does not show it."""
    parts, keys = [], []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type == "link_open" and (match := re.search(rf"/browse/({values.JIRA_KEY.pattern})", str(child.attrGet("href") or ""))):
            keys.append(match[1])
    text = "".join(parts)
    return text + "".join(f" [{key}]" for key in keys if key not in text)


def read_text(text: str) -> list[dict]:
    """Lines: a marker starts an entry, its indent gives the level, and wrapped lines join the block before them."""
    blocks: list[dict] = []
    fresh = True
    for line in text.splitlines():
        if not line.strip():
            fresh = True
            continue
        block = _line(line.expandtabs(4))
        if block["kind"] == "entry":
            block["level"] = (len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())) // 2
            blocks.append(block)
        elif re.match(r"#{1,6} \S", line):
            blocks.append(heading(len(line.split()[0]), line.lstrip("# ")))
        elif values.period_of(line.strip(" :")) or (line.rstrip().endswith(":") and len(line) < 80):
            blocks.append(heading(2, line.strip().rstrip(":")))
        elif blocks and not fresh and blocks[-1]["kind"] in ("text", "entry"):
            blocks[-1]["text"] = clean(f"{blocks[-1]['text']} {line}")
        else:
            blocks.append(block)
        fresh = False
        if len(blocks) >= MAX_BLOCKS:
            break
    return blocks


def read_pdf(data: bytes) -> list[dict]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UnreadableRoadmap("The PDF has a password. Save a copy without one, then upload it.")
        pages = [page.extract_text() or "" for page in reader.pages[:MAX_PDF_PAGES]]
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        if isinstance(exc, UnreadableRoadmap):
            raise
        raise UnreadableRoadmap("The PDF could not be read. Export it again, or upload the document it was made from.") from exc
    if sum(len(page.strip()) for page in pages) < 20 * max(len(pages), 1):
        raise UnreadableRoadmap("The PDF holds pictures of text, not text. Upload the document it was made from.")
    return read_text("\n".join(pages))


# ---- items -----------------------------------------------------------------------------------------------------------

def items_from(blocks: list[dict]) -> tuple[list[dict], list[str]]:
    items, warnings = _from_tables(blocks)
    entries = [block for block in blocks if block["kind"] == "entry"]
    if not items and entries:
        top = min(block["level"] for block in entries)
        items = _from_outline(blocks, lambda block: block["kind"] == "entry" and block["level"] == top)
    elif not items:
        levels = sorted({block["level"] for block in blocks if block["kind"] == "heading"})
        if levels:
            # One heading alone is the document's title, so the level below it holds the items.
            first = [block for block in blocks if block["kind"] == "heading" and block["level"] == levels[0]]
            level = levels[1] if len(first) == 1 and len(levels) > 1 else levels[0]
            items = _from_outline(blocks, lambda block: block["kind"] == "heading" and block["level"] == level
                                  and not values.period_of(block["text"].strip(" :")))
    if len(items) > tables.MAX_ITEMS:
        warnings.append(f"Only the first {tables.MAX_ITEMS} items were read.")
    return items[:tables.MAX_ITEMS], warnings


def _from_tables(blocks: list[dict]) -> tuple[list[dict], list[str]]:
    items: list[dict] = []
    warnings: list[str] = []
    section = ""
    for block in blocks:
        if block["kind"] == "heading":
            section = block["text"]
        if block["kind"] == "table" and (header := tables.find_header(block["rows"])) is not None:
            mapping = tables.guess_mapping(block["rows"][header])
            if "title" in mapping:
                found, notes = tables.items_from(block["rows"], header, mapping, section[:200])
                items += [_dated(item) for item in found]
                warnings += notes
    return items, warnings


def _dated(item: dict) -> dict:
    """An item without dates takes those of its section, such as ``Q1 2027``."""
    period = values.period_of(item["section"].strip(" :"))
    if period and not item["start_on"] and not item["due_on"]:
        item["start_on"], item["due_on"] = period[0].isoformat(), period[1].isoformat()
    return item


def _from_outline(blocks: list[dict], is_item) -> list[dict]:
    items: list[dict] = []
    section, details = "", []
    for block in blocks:
        if is_item(block):
            text = block["text"]
            done = re.match(r"\[([ xX])\]\s*", text)
            text = text[done.end():] if done else text
            if not text:
                continue
            title, _, rest = text.partition(": ") if len(text) > 120 else (text, "", "")
            items.append(_dated({"title": title[:300], "detail": rest, "owner": "", "goal": "", "reference": "", "section": section[:200],
                                 "status": "done" if done and done[1] in "xX" else "todo", "start_on": None, "due_on": None,
                                 "size": None, "priority": None, "jira_key": values.jira_key_in_prose(text)}))
        elif block["kind"] == "heading":
            section = block["text"]
        elif items and block["kind"] in ("entry", "text"):
            items[-1]["detail"] = f"{items[-1]['detail']} {block['text']}".strip()[:2_000]
    return items


def passages_from(blocks: list[dict]) -> list[dict]:
    """Running text in reading order, each with an id the model must cite."""
    texts = [block["text"] for block in blocks if block["kind"] in ("text", "entry") and len(block["text"]) >= 20]
    return [{"id": f"p{index + 1}", "text": text[:1_000]} for index, text in enumerate(texts[:MAX_PASSAGES])]
