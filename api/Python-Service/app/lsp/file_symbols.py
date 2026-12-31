"""The file as a caller: calls outside every function and method (@.archcore/graph-gaps/graph-gaps.spec.md, clause 10)."""

from __future__ import annotations

from typing import Any

FILE_CALL_KINDS = frozenset({"method_call", "static_call", "function_call", "new"})
_PREFIX = "file:"


def file_symbol(path: str) -> str:
    return _PREFIX + path


def file_path(scope: Any) -> str | None:
    """The path of a ``file:<path>`` scope; None for any other scope."""
    return scope[len(_PREFIX):] if isinstance(scope, str) and scope.startswith(_PREFIX) else None


def with_callers(definitions: list[dict[str, Any]], references: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``references`` where a call without a scope gets one: the function around its line, else its file. The PHP parser
    loses the scope after an anonymous class inside a method, so the lines are checked first."""
    if all(ref.get("scope") or ref.get("kind") not in FILE_CALL_KINDS for ref in references):
        return references
    functions: dict[str, list[dict[str, Any]]] = {}
    for record in definitions:
        if record.get("kind") in ("method", "function") and record.get("line") and record.get("end_line"):
            functions.setdefault(record.get("file") or "", []).append(record)
    out = []
    for ref in references:
        path, line = ref.get("file"), ref.get("line") or 0
        if not ref.get("scope") and ref.get("kind") in FILE_CALL_KINDS and path:
            around = [d for d in functions.get(path, []) if d["line"] <= line <= d["end_line"]]
            scope = min(around, key=lambda d: d["end_line"] - d["line"])["fqn"] if around else file_symbol(path)
            ref = {**ref, "scope": scope}
        out.append(ref)
    return out


def file_records(references: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One definition record for each file that calls something, once per file."""
    paths = dict.fromkeys(path for path in (file_path(ref.get("scope")) for ref in references) if path)
    return [{"kind": "file", "name": path, "fqn": file_symbol(path), "file": path, "line": 1} for path in paths]
