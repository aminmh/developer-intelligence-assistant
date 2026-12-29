"""Source that uses a table, in whatever language it is written, for a drafted check.

A place is found three ways: by the names of the table and its columns in the text, by symbols named after the table,
and by the description through the semantic index. What is quoted always comes from the revision's verified archive, so
a cited line is a line of that file (.archcore/data-repair/data-checks-and-repair.spec.md, clauses 12 and 13).
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Iterator

from data_checks.suggest import _singulars, _words
from guardrails.secrets import redact_or_block

WINDOW, LEAD = 60, 5                       # lines per excerpt, and how many of them come before the first match
MAX_EXCERPTS, MAX_PER_FILE, MAX_CHARS = 8, 2, 16_000
MAX_LINE, MAX_BYTES = 400, 1024 * 1024
_IDENTIFIER = re.compile(r"[^\W\d]\w*")
_TEST = re.compile(r"(^|/)(tests?|spec|specs|__tests__|fixtures?)/|[._-](test|spec)\.|_test\.", re.IGNORECASE)
# Formats that hold exported rows. Row values never go to a model, and none of these says how a value is calculated.
_EXPORTS = (".csv", ".tsv", ".psv", ".json", ".jsonl", ".ndjson", ".dump", ".bak")
_SQL = (".sql", ".psql", ".pgsql", ".mysql")
_ROWS = re.compile(r"\bvalues\s*\(|^\s*copy\b[^;]*\bfrom\s+stdin|<(table_data|row|pma_xml_export)\b", re.IGNORECASE | re.MULTILINE)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.DOTALL)
_EVERYWHERE = {("id",), ("name",), ("type",), ("created", "at"), ("updated", "at"), ("deleted", "at")}
logger = logging.getLogger(__name__)

Term = tuple[str, ...]


@dataclass(frozen=True)
class Excerpt:
    file: str
    start: int
    lines: tuple[str, ...]

    def text(self) -> str:
        return "\n".join(f"{number}: {line}" for number, line in enumerate(self.lines, self.start))


def terms_for(tables: list[dict[str, Any]], description: str) -> dict[Term, float]:
    """The names to look for, as words, with their weight. The first table is the one the check is about."""
    said = {form for word in _words(description) for form in _singulars(word)}
    terms: dict[Term, float] = {}
    for position, table in enumerate(tables):
        words = _words(table["name"])
        for last in _singulars(words[-1]) if words else ():
            terms[(*words[:-1], last)] = 3.0 if position == 0 else 1.5
        for column in table["columns"]:
            column_words = tuple(_words(column["name"]))
            if column_words in _EVERYWHERE or len("".join(column_words)) < 3:
                continue
            weight = (1.0 if position == 0 else 0.5) * (3.0 if said & set(column_words) else 1.0)
            terms[column_words] = max(terms.get(column_words, 0.0), weight)
    return terms


def find_source(project_id: str, revision_id: str, tables: list[dict[str, Any]], description: str) -> list[Excerpt]:
    """The excerpts that say most about the tables. Raises ToolCallRejected when the revision's source cannot be read."""
    from agent_tools.source import resolve_source
    from agent_tools.types import ToolContext

    context = ToolContext(workflow="chat", project_id=project_id, revision_id=revision_id)
    root = resolve_source(context)
    terms = terms_for(tables, description)
    anchors = {*_symbols(context, tables[0]["name"]), *_described(context, root, description)}
    return choose(root, _matches(root, terms), terms, anchors)


def choose(root: Any, matches: dict[str, dict[int, set[Term]]], terms: dict[Term, float],
           anchors: Iterable[tuple[str, int]] = ()) -> list[Excerpt]:
    """The windows with the most, and the rarest, of the names. A name that is everywhere says little."""
    spread: dict[Term, int] = defaultdict(int)
    for lines in matches.values():
        for term in set().union(*lines.values()):
            spread[term] += 1
    by_file: dict[str, list[int]] = defaultdict(list)
    for file, line in anchors:
        by_file[file].append(line)
    windows = []
    for file in sorted({*matches, *by_file}):
        lines = matches.get(file, {})
        found = []
        for first in sorted({*lines, *by_file[file]}):
            inside = set().union(*(names for line, names in lines.items() if first <= line < first + WINDOW - LEAD))
            score = sum(terms[term] / (1 + math.log(spread[term])) for term in inside)
            score += 1.5 * any(first <= line < first + WINDOW - LEAD for line in by_file[file])
            found.append((score * (0.3 if _TEST.search(file) else 1.0), file, first))
        found.sort(key=lambda item: (-item[0], item[2]))
        kept: list[tuple[float, str, int]] = []
        for window in found:
            if len(kept) < MAX_PER_FILE and all(abs(window[2] - other[2]) >= WINDOW for other in kept):
                kept.append(window)
        windows += kept
    windows.sort(key=lambda item: (-item[0], item[1], item[2]))
    excerpts, size = [], 0
    for _, file, first in windows:
        excerpt = _read(root, file, max(1, first - LEAD))
        if excerpt is None or size + len(excerpt.text()) > MAX_CHARS:
            continue
        excerpts.append(excerpt)
        size += len(excerpt.text())
        if len(excerpts) == MAX_EXCERPTS:
            break
    return excerpts


def _read(root: Any, file: str, start: int) -> Excerpt | None:
    """One window of a file. Secrets are removed from the whole file first: a pattern cannot see one that is cut in half."""
    from agent_tools.types import ToolCallRejected

    try:
        path = root.resolve_file(file)
        if path.stat().st_size > MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except (ToolCallRejected, OSError):
        return None
    if "\0" in text or holds_rows(file, text):
        return None
    whole = _PRIVATE_KEY.sub(lambda key: "[REDACTED:private_key]" + "\n" * key.group().count("\n"), text)
    clean = redact_or_block(whole).text.split("\n")
    if len(clean) != text.count("\n") + 1:
        return None                        # the line numbers would no longer be right
    lines = tuple(line.rstrip("\r")[:MAX_LINE] for line in clean[start - 1:start - 1 + WINDOW])
    return Excerpt(root.relative(path), start, lines) if any(lines) else None


def holds_rows(file: str, text: str) -> bool:
    """Whether the file looks like exported data instead of source."""
    name = file.lower()
    return name.endswith(_EXPORTS) or (name.endswith((*_SQL, ".xml")) and _ROWS.search(text) is not None)


# --- by name -------------------------------------------------------------------------------------------------------

def _matches(root: Any, terms: dict[Term, float]) -> dict[str, dict[int, set[Term]]]:
    """Per file and line, the names on it. order_items is also found as OrderItem, orderItems and getOrderItems."""
    from agent_tools.navigation import _excluded_dir_globs, _require, _stream_lines

    if not terms:
        return {}
    pattern = "|".join(sorted({"_?".join(map(re.escape, term)) for term in terms}))
    command = [_require("rg"), "--json", "--no-config", "--sort", "path", "--max-filesize", "1M", "--max-count", "200",
               "--ignore-case"]
    for glob in _excluded_dir_globs():
        command += ["--glob", glob]
    found: dict[str, dict[int, set[Term]]] = {}
    for line in _stream_lines([*command, "-e", pattern, "--", "."], root.path):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") != "match":
            continue
        path = (event["data"]["path"].get("text") or "").removeprefix("./")
        text = event["data"]["lines"].get("text") or ""
        if not path or len(text) > 2_000 or root.is_excluded(path):       # a longer line is generated code
            continue
        names = {term for identifier in _IDENTIFIER.findall(text) for term in _contained(_words(identifier), terms)}
        if names:
            found.setdefault(path, {})[event["data"]["line_number"]] = names
    return found


def _contained(words: list[str], terms: dict[Term, float]) -> Iterator[Term]:
    for start in range(len(words)):
        for end in range(start + 1, len(words) + 1):
            if tuple(words[start:end]) in terms:
                yield tuple(words[start:end])


# --- by symbol and by meaning --------------------------------------------------------------------------------------

def _symbols(context: Any, table: str) -> list[tuple[str, int]]:
    """Definitions named after the table in the symbol graph, for example a class Order for orders."""
    from agent_tools.navigation import _symbol_lookup

    words = _words(table)
    names = {"".join(word.capitalize() for word in (*words[:-1], last)) for last in _singulars(words[-1])} if words else set()
    places = []
    for name in sorted(names):
        try:
            items = _symbol_lookup({"symbol": name, "max_results": 5}, context)["items"]
        except Exception as exc:  # noqa: BLE001 — the graph only adds places; the text search stands without it
            logger.info("data_check_symbol_lookup_failed error_type=%s", type(exc).__name__)
            return places
        places += [(item["path"], item["line"]) for item in items if item.get("path") and isinstance(item.get("line"), int)]
    return places


def _described(context: Any, root: Any, description: str) -> list[tuple[str, int]]:
    """Places the semantic index finds for the description."""
    try:
        from agent_tools.navigation import _graph_path
        from index.code_names import project_code_names
        from index.llamaindex_layer import CodePropertyGraph
        from telemetry.registry import default_registry

        snapshot = default_registry().get_by_revision_id(context.project_id, context.revision_id)
        result = CodePropertyGraph().hybrid_retrieve(description, snapshot["collection_name"], limit=5,
                                                     join_sibling=False, apply_rerank=False,
                                                     code_names=lambda: project_code_names(context.project_id, description))
        places = []
        for hit in result.get("results") or []:
            payload = hit.get("payload") or {}
            path = _graph_path(payload.get("file_path") or payload.get("file"), root)
            line = payload.get("start_line") or payload.get("line")
            if path and type(line) is int and line > 0 and not root.is_excluded(path):
                places.append((path, line))
        return places
    except Exception as exc:  # noqa: BLE001 — as above
        logger.info("data_check_semantic_search_failed error_type=%s", type(exc).__name__)
        return []
