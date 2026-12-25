"""The check model: a structured statement of what a correct row looks like. It is never SQL.

``parse_check`` is the only way in. It takes untrusted JSON, refuses anything outside the model, and returns a
normalized ``Check``. Standard library only: the Runtime helper loads this package by path.

Shape of a definition::

    {"kind": ..., "namespace": ..., "table": ..., "columns": [...], "parameters": {...}, "filter": <expression> | null}

``namespace`` is the schema of the table. Where a database has no schemas inside it, that is the name of the database,
which often differs between environments. There it is null: the check then means whichever database it runs on.

Parameters per kind (every kind also takes an optional ``time_column``):

- ``orphan``: ``target_table``, ``target_columns``, optional ``target_namespace`` and ``soft_delete_column``
- ``allowed_values``: ``values``, a list of constants of one type
- ``required_when``: ``condition``, an expression on the checked row
- ``order``: none; the first column must not be later or larger than the second
- ``range``: ``minimum`` and/or ``maximum``, numeric constants
- ``aggregate_match``: ``children``, ``expression``, optional ``tolerance``
- ``duplicate``: none; the columns are the key

Expressions are JSON objects with an ``op``::

    {"op": "column", "name": "discount"}
    {"op": "constant", "type": "decimal", "value": "0.01"}
    {"op": "-", "args": [<expression>, <expression>]}
    {"op": "sum", "child": "items", "args": [<expression on the child row>]}

A null value is bad only for ``required_when`` and, when the expected value is not null, ``aggregate_match``.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterator

KINDS = ("orphan", "allowed_values", "required_when", "order", "range", "aggregate_match", "duplicate")
AGGREGATES = ("sum", "count", "min", "max")
CONSTANT_TYPES = ("text", "integer", "decimal", "boolean", "date", "datetime")

_ARITHMETIC = ("+", "-", "*", "/")
_COMPARISON = ("=", "<>", "<", "<=", ">", ">=")
_NUMERIC = ("integer", "decimal")
_CHILD_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_NUMBER = {"integer": re.compile(r"-?[0-9]{1,38}"), "decimal": re.compile(r"-?[0-9]{1,38}(\.[0-9]{1,30})?")}

MAX_COLUMNS, MAX_VALUES, MAX_CHILDREN = 16, 200, 8
MAX_DEPTH, MAX_NODES, MAX_TEXT = 20, 200, 1000


class CheckError(ValueError):
    """The definition is not a valid check. The message names the field."""


@dataclass(frozen=True)
class Check:
    """A normalized definition. Build it with ``parse_check``."""

    definition: dict[str, Any]

    @property
    def kind(self) -> str:
        return self.definition["kind"]

    @property
    def table(self) -> tuple[str | None, str]:
        return self.definition["namespace"], self.definition["table"]

    @property
    def columns(self) -> list[str]:
        return self.definition["columns"]

    @property
    def parameters(self) -> dict[str, Any]:
        return self.definition["parameters"]

    @property
    def filter(self) -> dict[str, Any] | None:
        return self.definition["filter"]

    def in_database(self, name: str) -> Check:
        """This check for one database, if it leaves the database open. Its digest is another one."""
        if self.definition["namespace"] is not None:
            return self
        parameters = dict(self.parameters)
        if "target_namespace" in parameters:
            parameters["target_namespace"] = name
        if "children" in parameters:
            parameters["children"] = [{**child, "namespace": name} for child in parameters["children"]]
        return parse_check({**self.definition, "namespace": name, "parameters": parameters})

    def digest(self) -> str:
        """SHA-256 of the canonical form. Execution tokens are bound to it."""
        text = json.dumps(self.definition, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def target_columns(self) -> list[str]:
        """Columns of the checked table that the check uses, in the order they first appear."""
        found = list(self.columns)
        parameters = self.parameters
        for expression in (parameters.get("condition"), parameters.get("expression"), self.filter):
            found += [node["name"] for node, child in _walk(expression) if node["op"] == "column" and child is None]
        for child in parameters.get("children", []):
            found += child["parent_columns"]
        found.append(parameters.get("time_column"))
        return [name for name in dict.fromkeys(found) if name is not None]

    def references(self) -> dict[tuple[str, str], list[str]]:
        """Every table and column the check names, for comparison with the live catalog."""
        used: dict[tuple[str, str], list[str]] = {self.table: self.target_columns()}
        parameters = self.parameters
        if self.kind == "orphan":
            names = parameters["target_columns"] + [parameters["soft_delete_column"]]
            used.setdefault((parameters["target_namespace"], parameters["target_table"]), []).extend(
                name for name in names if name is not None)
        for child in parameters.get("children", []):
            names = child["columns"] + [node["name"] for node, _ in _walk(child["filter"]) if node["op"] == "column"]
            names += [node["name"] for node, owner in _walk(parameters["expression"])
                      if node["op"] == "column" and owner == child["name"]]
            used.setdefault((child["namespace"], child["table"]), []).extend(names)
        return {table: list(dict.fromkeys(names)) for table, names in used.items()}


def _walk(node: dict[str, Any] | None, child: str | None = None) -> Iterator[tuple[dict[str, Any], str | None]]:
    """Each node with the child table its columns belong to, or None for the checked table."""
    if node is None:
        return
    child = node.get("child", child)
    yield node, child
    for argument in node.get("args", []):
        yield from _walk(argument, child)


def parse_check(value: Any) -> Check:
    raw = _object(value, "check", {"kind", "namespace", "table", "columns"}, {"parameters", "filter"})
    kind = raw["kind"]
    if not isinstance(kind, str) or kind not in KINDS:
        raise CheckError(f"kind must be one of: {', '.join(KINDS)}.")
    namespace = _optional_name(raw["namespace"], "namespace")
    least, most = {"order": (2, 2), "orphan": (1, MAX_COLUMNS), "duplicate": (1, MAX_COLUMNS)}.get(kind, (1, 1))
    columns = _names(raw["columns"], "columns", least, most)
    parameters = raw.get("parameters")
    return Check({
        "kind": kind,
        "namespace": namespace,
        "table": _name(raw["table"], "table"),
        "columns": columns,
        "parameters": _PARAMETERS[kind]({} if parameters is None else parameters, namespace, columns),
        "filter": _optional_condition(raw.get("filter"), "filter"),
    })


# --- parameters per kind -------------------------------------------------------------------------------------------

def _orphan(value: Any, namespace: str | None, columns: list[str]) -> dict[str, Any]:
    raw = _parameters(value, {"target_table", "target_columns"}, {"target_namespace", "soft_delete_column"})
    return {
        "target_namespace": _namespace(raw.get("target_namespace"), namespace, "parameters.target_namespace"),
        "target_table": _name(raw["target_table"], "parameters.target_table"),
        "target_columns": _names(raw["target_columns"], "parameters.target_columns", len(columns), len(columns),
                                 distinct=True),
        "soft_delete_column": _optional_name(raw.get("soft_delete_column"), "parameters.soft_delete_column"),
        "time_column": raw["time_column"],
    }


def _allowed_values(value: Any, namespace: str | None, columns: list[str]) -> dict[str, Any]:
    raw = _parameters(value, {"values"})
    items = _list(raw["values"], "parameters.values", 1, MAX_VALUES)
    values = [_constant(item, f"parameters.values[{index}]") for index, item in enumerate(items)]
    if len({item["type"] for item in values}) > 1:
        raise CheckError("parameters.values must all have one type.")
    return {"values": values, "time_column": raw["time_column"]}


def _required_when(value: Any, namespace: str | None, columns: list[str]) -> dict[str, Any]:
    raw = _parameters(value, {"condition"})
    return {"condition": _condition(raw["condition"], "parameters.condition"), "time_column": raw["time_column"]}


def _no_parameters(value: Any, namespace: str | None, columns: list[str]) -> dict[str, Any]:
    return {"time_column": _parameters(value)["time_column"]}


def _range(value: Any, namespace: str | None, columns: list[str]) -> dict[str, Any]:
    raw = _parameters(value, set(), {"minimum", "maximum"})
    limits = {}
    for side in ("minimum", "maximum"):
        item = raw.get(side)
        limits[side] = None if item is None else _constant(item, f"parameters.{side}", _NUMERIC)
    if limits["minimum"] is None and limits["maximum"] is None:
        raise CheckError("parameters needs a minimum or a maximum.")
    return {**limits, "time_column": raw["time_column"]}


def _aggregate_match(value: Any, namespace: str | None, columns: list[str]) -> dict[str, Any]:
    raw = _parameters(value, {"children", "expression"}, {"tolerance"})
    children, names = [], set()
    for index, item in enumerate(_list(raw["children"], "parameters.children", 1, MAX_CHILDREN)):
        path = f"parameters.children[{index}]"
        child = _object(item, path, {"name", "table", "columns", "parent_columns"}, {"namespace", "filter"})
        name = child["name"]
        if not isinstance(name, str) or not _CHILD_NAME.fullmatch(name) or name in names:
            raise CheckError(f"{path}.name must be a unique short name in lower case.")
        names.add(name)
        link = _names(child["columns"], f"{path}.columns", 1, MAX_COLUMNS)
        children.append({
            "name": name,
            "namespace": _namespace(child.get("namespace"), namespace, f"{path}.namespace"),
            "table": _name(child["table"], f"{path}.table"),
            "columns": link,
            "parent_columns": _names(child["parent_columns"], f"{path}.parent_columns", len(link), len(link)),
            "filter": _optional_condition(child.get("filter"), f"{path}.filter"),
        })
    reader = _ExpressionReader("parameters.expression", names)
    expression = reader.value(raw["expression"])
    used = {node["child"] for node, _ in _walk(expression) if "child" in node}
    if used != names:
        raise CheckError("parameters.expression must calculate something from every child table, "
                         f"but does not use: {', '.join(sorted(names - used))}.")
    tolerance = _constant({"type": "decimal", "value": "0"} if raw.get("tolerance") is None else raw["tolerance"],
                          "parameters.tolerance", _NUMERIC)
    if tolerance["value"].startswith("-"):
        raise CheckError("parameters.tolerance must not be negative.")
    return {"children": children, "expression": expression, "tolerance": tolerance, "time_column": raw["time_column"]}


_PARAMETERS = {
    "orphan": _orphan, "allowed_values": _allowed_values, "required_when": _required_when, "order": _no_parameters,
    "range": _range, "aggregate_match": _aggregate_match, "duplicate": _no_parameters,
}


def _parameters(value: Any, required: set[str] = frozenset(), optional: set[str] = frozenset()) -> dict[str, Any]:
    raw = _object(value, "parameters", set(required), set(optional) | {"time_column"})
    return {**raw, "time_column": _optional_name(raw.get("time_column"), "parameters.time_column")}


# --- expressions ---------------------------------------------------------------------------------------------------

class _ExpressionReader:
    """Reads one expression. A value and a condition are different things and never stand in for each other."""

    def __init__(self, path: str, children: set[str] = frozenset()):
        self.path, self.children, self.nodes = path, children, 0

    def value(self, raw: Any, depth: int = 0, inside: bool = False) -> dict[str, Any]:
        op, raw = self._open(raw, depth)
        if op == "column":
            self._keys(raw, {"op", "name"})
            return {"op": op, "name": _name(raw["name"], f"{self.path}: column name")}
        if op == "constant":
            self._keys(raw, {"op", "type", "value"})
            return {"op": op, **_constant({"type": raw["type"], "value": raw["value"]}, f"{self.path}: constant")}
        if op in AGGREGATES:
            return self._aggregate(op, raw, depth, inside)
        if op == "round":
            self._keys(raw, {"op", "args", "digits"})
            digits = raw["digits"]
            if type(digits) is not int or not 0 <= digits <= 30:
                raise CheckError(f"{self.path}: round needs digits from 0 to 30.")
            return {"op": op, "args": self._values(raw, 1, 1, depth, inside), "digits": digits}
        if op in _ARITHMETIC or op == "coalesce":
            self._keys(raw, {"op", "args"})
            return {"op": op, "args": self._values(raw, 2, 2 if op in ("-", "/") else 10, depth, inside)}
        raise CheckError(f"{self.path}: {op!r} does not give a value here.")

    def condition(self, raw: Any, depth: int = 0) -> dict[str, Any]:
        op, raw = self._open(raw, depth)
        self._keys(raw, {"op", "args"})
        if op in _COMPARISON:
            return {"op": op, "args": self._values(raw, 2, 2, depth, False)}
        if op in ("is_null", "is_not_null"):
            return {"op": op, "args": self._values(raw, 1, 1, depth, False)}
        if op in ("and", "or", "not"):
            least, most = (1, 1) if op == "not" else (2, 20)
            items = _list(raw["args"], f"{self.path}: {op} args", least, most)
            return {"op": op, "args": [self.condition(item, depth + 1) for item in items]}
        raise CheckError(f"{self.path}: {op!r} is not a condition.")

    def _aggregate(self, op: str, raw: dict[str, Any], depth: int, inside: bool) -> dict[str, Any]:
        if inside:
            raise CheckError(f"{self.path}: {op} cannot stand inside another calculation over child rows.")
        self._keys(raw, {"op", "child"} if op == "count" and "args" not in raw else {"op", "child", "args"})
        child = raw["child"]
        if not isinstance(child, str) or child not in self.children:
            raise CheckError(f"{self.path}: {op} must name a declared child table.")
        node = {"op": op, "child": child}
        if "args" in raw:                  # count alone counts rows
            node["args"] = self._values(raw, 1, 1, depth, True)
        return node

    def _values(self, raw: dict[str, Any], least: int, most: int, depth: int, inside: bool) -> list[dict[str, Any]]:
        items = _list(raw["args"], f"{self.path}: {raw['op']} args", least, most)
        return [self.value(item, depth + 1, inside) for item in items]

    def _open(self, raw: Any, depth: int) -> tuple[str, dict[str, Any]]:
        self.nodes += 1
        if depth > MAX_DEPTH or self.nodes > MAX_NODES:
            raise CheckError(f"{self.path} is too long or too deeply nested.")
        if not isinstance(raw, dict) or not isinstance(raw.get("op"), str):
            raise CheckError(f"{self.path} must be an expression object with an op.")
        return raw["op"], raw

    def _keys(self, raw: dict[str, Any], expected: set[str]) -> None:
        if set(raw) != expected:
            raise CheckError(f"{self.path}: {raw['op'][:40]!r} takes exactly: {', '.join(sorted(expected))}.")


def _condition(value: Any, path: str) -> dict[str, Any]:
    return _ExpressionReader(path).condition(value)


def _optional_condition(value: Any, path: str) -> dict[str, Any] | None:
    return None if value is None else _condition(value, path)


# --- small parts ---------------------------------------------------------------------------------------------------

def _constant(value: Any, path: str, types: tuple[str, ...] = CONSTANT_TYPES) -> dict[str, Any]:
    """A typed constant. Values are kept as text, so a decimal keeps every digit."""
    raw = _object(value, path, {"type", "value"})
    kind, content = raw["type"], raw["value"]
    if not isinstance(kind, str) or kind not in types:
        raise CheckError(f"{path}.type must be one of: {', '.join(types)}.")
    if kind == "boolean":
        if type(content) is not bool:
            raise CheckError(f"{path}.value must be true or false.")
        return {"type": kind, "value": content}
    if kind == "integer" and type(content) is int:
        content = str(content)
    if not isinstance(content, str):
        raise CheckError(f"{path}.value must be given as text.")
    if kind in _NUMBER:
        if not _NUMBER[kind].fullmatch(content):
            raise CheckError(f"{path}.value is not a plain {kind} number.")
    elif kind == "text":
        if len(content) > MAX_TEXT or "\0" in content or not _encodable(content):
            raise CheckError(f"{path}.value must be valid text of at most {MAX_TEXT} characters.")
    else:
        content = _moment(content, kind, path)
    return {"type": kind, "value": content}


def _moment(content: str, kind: str, path: str) -> str:
    try:
        if kind == "date":
            return date.fromisoformat(content).isoformat()
        moment = datetime.fromisoformat(content)
    except ValueError:
        raise CheckError(f"{path}.value is not a valid {kind}.") from None
    if moment.tzinfo is not None:
        raise CheckError(f"{path}.value must not have a time zone.")
    return moment.isoformat(sep=" ")


def _object(value: Any, path: str, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CheckError(f"{path} must be an object.")
    missing, unknown = required - set(value), set(value) - required - optional
    if missing:
        raise CheckError(f"{path} needs: {', '.join(sorted(missing))}.")
    if unknown:
        raise CheckError(f"{path} has unknown fields: {', '.join(sorted(str(key)[:40] for key in unknown))}.")
    return value


def _list(value: Any, path: str, least: int, most: int) -> list[Any]:
    if not isinstance(value, list) or not least <= len(value) <= most:
        size = str(least) if least == most else f"{least} to {most}"
        raise CheckError(f"{path} must be a list of {size}.")
    return value


def _names(value: Any, path: str, least: int, most: int, distinct: bool = True) -> list[str]:
    names = [_name(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path, least, most))]
    if distinct and len(set(names)) != len(names):
        raise CheckError(f"{path} names a column twice.")
    return names


def _name(value: Any, path: str) -> str:
    """Only the shape. Which characters are safe to quote is the renderer's rule."""
    if not isinstance(value, str) or not value or len(value) > 128 or not _encodable(value):
        raise CheckError(f"{path} must be a name of 1 to 128 characters.")
    return value


def _namespace(value: Any, own: str | None, path: str) -> str | None:
    """Where another table of the check is: by default in the namespace of the checked table."""
    if value is not None and own is None:
        raise CheckError(f"{path} must be left out when the check itself names no namespace.")
    return own if value is None else _name(value, path)


def _optional_name(value: Any, path: str) -> str | None:
    return None if value is None else _name(value, path)


def _encodable(value: str) -> bool:
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True
