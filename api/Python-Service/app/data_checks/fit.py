"""Whether the types of the live columns let a check be trusted and a repair be undone.

Rare types are refused here instead of being handled one by one: a refusal is easy to understand, and a wrong count or a
changed value is not. Standard library only, because the Runtime helper loads this package by path.

``types`` is ``{(namespace, table): {column: type}}`` as the live catalog gives it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

from .model import Check, _walk
from .repair import Repair, RepairError

_COMPARE = {"=", "<>", "<", "<=", ">", ">="}
_COMBINE = {"+", "-", "*", "/", "coalesce"}


class TypeRefused(ValueError):
    """The types of the columns make the result unreliable. The message says which column and what to do."""


@dataclass(frozen=True)
class Side:
    """One side of a comparison, a calculation or an assignment."""

    columns: tuple[tuple[str, str], ...] = ()      # name and type of every column in it
    constant: dict[str, Any] | None = None
    plain: bool = True                             # one column or one constant, and no calculation


def _meetings(check: Check, repair: Repair | None, types: dict) -> Iterator[tuple[str, list[Side]]]:
    """Everything that meets in the check and its repair. A column that is only tested for null meets nothing."""
    parameters, row = check.parameters, check.table
    children = {child["name"]: (child["namespace"], child["table"]) for child in parameters.get("children", [])}

    def column(name: str, table: Any = row) -> Side:
        return Side(((name, types[table][name]),))

    def side(node: dict[str, Any], owner: str | None, table: Any) -> Side:
        if node["op"] == "constant":
            return Side(constant=node)
        # A number of rows is a whole number, whatever the counted column holds.
        counted = {id(item) for part, _ in _walk(node, owner) if part["op"] == "count" for item, _ in _walk(part)}
        found = tuple((item["name"], types[children.get(at, table)][item["name"]])
                      for item, at in _walk(node, owner) if item["op"] == "column" and id(item) not in counted)
        return Side(found, plain=node["op"] == "column")

    def inside(root: dict[str, Any] | None, table: Any = row) -> Iterator[tuple[str, list[Side]]]:
        for node, owner in _walk(root):
            if node["op"] in _COMPARE | _COMBINE:
                yield node["op"], [side(item, owner, table) for item in node["args"]]

    yield from inside(check.filter)
    if check.kind == "orphan":
        parent = (parameters["target_namespace"], parameters["target_table"])
        for name, target in zip(check.columns, parameters["target_columns"]):
            yield "=", [column(name), column(target, parent)]
    elif check.kind == "allowed_values":
        for value in parameters["values"]:
            yield "=", [column(check.columns[0]), Side(constant=value)]
    elif check.kind == "range":
        for value in filter(None, (parameters["minimum"], parameters["maximum"])):
            yield "<", [column(check.columns[0]), Side(constant=value)]
    elif check.kind == "order":
        yield ">", [column(name) for name in check.columns]
    elif check.kind == "required_when":
        yield from inside(parameters["condition"])
    elif check.kind == "aggregate_match":
        yield from inside(parameters["expression"])
        yield "match", [column(check.columns[0]), side(parameters["expression"], None, row)]
        for child in parameters["children"]:
            table = (child["namespace"], child["table"])
            yield from inside(child["filter"], table)
            for name, own in zip(child["columns"], child["parent_columns"]):
                yield "=", [column(name, table), column(own)]
    if repair is None:
        return
    target = column(repair.column)
    if repair.rule == "set_value":
        yield "set", [target, Side(constant=repair.definition["value"])]
    elif repair.rule == "set_column":
        yield "set", [target, column(repair.source)]
    for pair in repair.definition.get("mapping", []):
        yield "=", [target, Side(constant=pair["from"])]
        yield "set", [target, Side(constant=pair["to"])]


def refuse_unreliable(check: Check, types: dict, dialect: Any) -> None:
    """A check whose comparisons the database would answer wrongly, because of how it stores the numbers."""
    for operator, sides in _meetings(check, None, types):
        columns = [item for side in sides for item in side.columns]
        rough = [name for name, kind in columns if dialect.precision(kind)]
        text = [name for name, kind in columns if any(side.constant and side.constant["type"] == "text" for side in sides)
                and (dialect.precision(kind) or dialect.family(kind) in ("number", "calendar", "zoned"))]
        if operator in _COMPARE and text:
            raise TypeRefused(f"This check compares {text[0]} with a text, but it holds numbers or dates. Change the check.")
        # MySQL and MariaDB guess here: "12abc" is 12, and an enum counts as the position of its value.
        written = [name for name, kind in columns if dialect.family(kind) in ("text", "enum", "binary")]
        other = [side for side in sides if side.constant and side.constant["type"] != "text"
                 or any(dialect.precision(kind) or dialect.family(kind) in ("number", "calendar", "zoned") for _, kind in side.columns)]
        if written and other and operator != "coalesce":
            raise TypeRefused(f"{written[0]} holds text, but this check compares it with a number or a date, and the database would guess "
                              "what the text means. Compare it with a text, or with a column of the same type.")
        if not rough:
            continue
        if operator == "match" and not check.parameters["tolerance"]["value"].strip("0."):
            raise TypeRefused(f"{rough[0]} holds approximate numbers, so equal amounts can differ in the last digits. "
                              "Give this check a tolerance of half the smallest amount, such as 0.005.")
        if operator in _COMPARE and not _exact_enough(sides, dialect):
            raise TypeRefused(f"{rough[0]} holds approximate numbers, and this comparison would be wrong for some rows. Compare it with a "
                              "whole number, or use a check with a tolerance.")


def _exact_enough(sides: list[Side], dialect: Any) -> bool:
    """A double is what the server makes of the same digits. A single is not, unless the number is whole."""
    if not all(side.plain for side in sides):
        return False
    constants = [side.constant for side in sides if side.constant]
    kinds = [kind for side in sides for _, kind in side.columns]
    if constants:
        fraction = str(constants[0]["value"]).partition(".")[2].strip("0")
        return dialect.precision(kinds[0]) == "double" or not fraction
    return len(set(map(dialect.precision, kinds))) == 1


def refuse_types(check: Check, repair: Repair, types: dict, dialect: Any, *, domains: list[str], enums: list[str],
                 primary_key: list[str]) -> None:
    """A repair is offered for the common types only: the ones whose values are copied and compared without a loss."""
    own = types[check.table]
    column, kind = repair.column, own[repair.column]
    rough = [name for name in dict.fromkeys([*primary_key, column]) if dialect.precision(own[name])]
    if repair.rule == "recalculate":
        rough += [name for operator, sides in _meetings(check, None, types) if operator == "match"
                  for side in sides for name, other in side.columns if dialect.precision(other)]
    if rough:
        raise RepairError(f"{rough[0]} holds approximate numbers (floating point), so an undo could not tell which rows it changed. "
                          "The check still finds the rows.")
    family = "enum" if column in enums else dialect.family(kind)
    if column in domains or family is None or (family == "binary" and repair.rule != "set_null"):
        raise RepairError(f"Repairs do not support the type of {column}. The check still finds the rows.")
    if repair.source:
        other = own[repair.source]
        same = kind == other if family == "enum" or repair.source in enums else family == dialect.family(other)
        if not same:
            raise RepairError(f"{repair.source} has another type than {column}, so its value could change on the way. "
                              "Choose a column of the same type.")


def needs_zone(check: Check, repair: Repair, types: dict, dialect: Any) -> bool:
    """Whether the result differs between time zones: a point in time meets something that is not one."""
    for _, sides in _meetings(check, repair, types):
        zoned = [dialect.has_zone(kind) for side in sides for _, kind in side.columns]
        if any(zoned) and (not all(zoned) or any(side.constant for side in sides)):
            return True
    return False
