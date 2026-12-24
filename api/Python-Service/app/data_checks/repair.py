"""How the bad rows of a check get right values: a structured rule, never SQL.

``parse_repair`` is the only way in. A rule fits the kind of its check, and its values come from the database or from the
developer. Nothing here guesses one (.archcore/data-repair/data-checks-and-repair.spec.md, clauses 37 to 41). Standard
library only: the Runtime helper loads this package by path.

Shape of a rule::

    {"rule": "set_null",     "column": "customer_id"}
    {"rule": "set_value",    "column": "customer_id", "value": {"type": "integer", "value": "7"}}
    {"rule": "set_column",   "column": "ends_at", "source": "starts_at"}
    {"rule": "map_values",   "column": "status", "mapping": [{"from": <constant>, "to": <constant>}]}
    {"rule": "recalculate",  "column": "total"}
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .model import MAX_VALUES, Check, CheckError, _constant, _list, _name, _object

# The rules per kind of check. A duplicate has none: which of the rows is the right one is not in the database.
RULES: dict[str, tuple[str, ...]] = {
    "orphan": ("set_null", "set_value"),
    "allowed_values": ("map_values",),
    "required_when": ("set_column", "set_value"),
    "order": ("set_column", "set_value"),
    "range": ("set_column", "set_value"),
    "aggregate_match": ("recalculate",),
    "duplicate": (),
}
_FIELDS = {"set_null": set(), "set_value": {"value"}, "set_column": {"source"}, "map_values": {"mapping"}, "recalculate": set()}


class RepairError(ValueError):
    """The rule does not fit the check or its table. The message says why."""


@dataclass(frozen=True)
class Repair:
    """A normalized rule. Build it with ``parse_repair``."""

    definition: dict[str, Any]

    @property
    def rule(self) -> str:
        return self.definition["rule"]

    @property
    def column(self) -> str:
        return self.definition["column"]

    @property
    def source(self) -> str | None:
        return self.definition.get("source")

    def digest(self, check: Check) -> str:
        """SHA-256 of the check together with the rule. A changed check or rule needs a new preview."""
        text = json.dumps({"check": check.definition, "repair": self.definition}, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True)
        return hashlib.sha256(text.encode()).hexdigest()


def parse_repair(value: Any, check: Check) -> Repair:
    try:
        return Repair(_parse(value, check))
    except CheckError as exc:
        raise RepairError(str(exc)) from None


def _parse(value: Any, check: Check) -> dict[str, Any]:
    offered = RULES[check.kind]
    if not offered:
        raise RepairError("Which of the repeated rows is the right one cannot be calculated, so there is no repair for this "
                          "check. Look at the rows, or at a backup, an audit table or the logs.")
    rule = value.get("rule") if isinstance(value, dict) else None
    if not isinstance(rule, str) or rule not in offered:
        raise RepairError(f"repair.rule must be one of: {', '.join(offered)}.")
    raw = _object(value, "repair", {"rule", "column"} | _FIELDS[rule])
    column = _name(raw["column"], "repair.column")
    if column not in check.columns:
        raise RepairError(f"repair.column must be one of: {', '.join(check.columns)}.")
    definition = {"rule": rule, "column": column}
    if rule == "set_value":
        if check.kind == "orphan" and len(check.columns) > 1:
            raise RepairError("A reference over several columns can only be set to null.")
        definition["value"] = _constant(raw["value"], "repair.value")
    elif rule == "set_column":
        definition["source"] = _name(raw["source"], "repair.source")
        if definition["source"] == column:
            raise RepairError("repair.source must be another column.")
    elif rule == "map_values":
        definition["mapping"] = _mapping(raw["mapping"], check.parameters["values"])
    elif rule == "recalculate" and any((child["namespace"], child["table"]) == check.table for child in check.parameters["children"]):
        raise RepairError("The calculation reads the table it would change, so the repair of one row could change what is "
                          "right for another. The check still finds the rows.")
    return definition


def _mapping(value: Any, allowed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs = []
    for index, item in enumerate(_list(value, "repair.mapping", 1, MAX_VALUES)):
        path = f"repair.mapping[{index}]"
        pair = _object(item, path, {"from", "to"})
        wrong, right = _constant(pair["from"], f"{path}.from"), _constant(pair["to"], f"{path}.to")
        if right not in allowed:
            raise RepairError(f"{path}.to must be one of the values that the check allows.")
        if wrong["type"] != right["type"] and {wrong["type"], right["type"]} != {"integer", "decimal"}:
            raise RepairError(f"{path} must have one type on both sides.")
        if wrong in allowed:
            raise RepairError(f"{path}.from is a value that the check allows.")
        if any(wrong == other["from"] for other in pairs):
            raise RepairError(f"{path}.from is there twice.")
        pairs.append({"from": wrong, "to": right})
    return pairs


def refuse_unsafe(repair: Repair, table: dict[str, Any]) -> None:
    """What only the live catalog can tell. ``table`` comes from the helper's catalog queries."""
    column = repair.column
    if not table["transactional"]:
        raise RepairError("This table is stored without transactions, so an update that fails half way could not be undone. "
                          "The check still finds the rows.")
    if table["inherited"]:
        raise RepairError("Other tables inherit from this one, and two of their rows can share a key, so an undo could mix them up. "
                          "Make a check for each table.")
    if table["partition"]:
        raise RepairError("This table is one part of a partitioned table. Make the check for the whole table instead.")
    if not table["primary_key"]:
        raise RepairError("This table has no primary key, so a repair could not name the rows it changes. The check still finds them.")
    if column in table["primary_key"]:
        raise RepairError(f"{column} is part of the primary key, and other rows can refer to it. The check still finds the rows.")
    moving = [name for name in table["primary_key"] if name in table["on_update"]]
    if moving:
        raise RepairError(f"The database sets {moving[0]} to the current time on every update, and it is part of the primary key. "
                          "An undo could not find the row again. The check still finds the rows.")
    calculated = [name for name in table["primary_key"] if name in table["calculated"]]
    if calculated:
        raise RepairError(f"The database calculates {calculated[0]} from other columns, and it is part of the primary key. If it "
                          "changed, an undo could not find the row again. The check still finds the rows.")
    # A calculated column can change with the repaired one, and take the rows that refer to it along.
    followers = [item for item in table["references"] if item["column"] == column or item["column"] in table["calculated"]]
    if followers:
        raise RepairError(f"The table {followers[0]['table']} refers to {followers[0]['column']} with a foreign key that changes its own "
                          "rows on every update, and an undo could not put those back. The check still finds the rows.")
    if column in table["generated"]:
        raise RepairError(f"The database calculates {column} itself, so it cannot be set. Repair the columns it is calculated from.")
    if repair.rule == "set_null" and column not in table["nullable"]:
        raise RepairError(f"{column} cannot be empty in this table. Set it to an existing row instead.")
