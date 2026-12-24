"""The only source of SQL for data checks. It builds statements from a validated check and accepts no SQL text.

Everything an engine does differently is in its dialect class. Standard library only: the Runtime helper loads this
package by path and renders the SQL itself.

Detection uses no CTE and no window function, because MySQL 5.7 has neither. Each calculation over child rows is its
own correlated subquery, so two child tables on one parent never multiply each other's rows, and the same expression
can later guard a single row in an update.
"""
from __future__ import annotations

import unicodedata
from typing import Any

from .model import Check, parse_check

ROW, PARENT, CHILD = "t", "p", "c"        # aliases: the checked row, a referenced parent, a child row
SAMPLE_LIMIT = 20
FILE_LIMIT = 100                          # rows the downloaded query lists


class RenderError(ValueError):
    """The check is valid but cannot be written safely for this engine."""


class UnsupportedEngine(RenderError):
    """No dialect knows this engine."""


# --- dialects ------------------------------------------------------------------------------------------------------

class Dialect:
    """What the renderer needs to know about one engine."""

    name = ""
    quote = ""
    json_object = ""
    fence = ""                             # keeps the planner from repeating a subquery's expressions
    namespace_is_database = False          # no schemas inside a database, so a check can leave the name open

    def identifier(self, name: str) -> str:
        # A backslash starts a client command, and a control character can end a line the client reads.
        if not name or "\\" in name or any(unicodedata.category(char) in ("Cc", "Zl", "Zp") for char in name):
            raise RenderError("A table or column name contains a backslash or a control character, "
                              "so it cannot be used in a check.")
        if not self.fits(name):
            raise RenderError(f"A table or column name is longer than {self.name} allows.")
        return self.quote + name.replace(self.quote, self.quote * 2) + self.quote

    def fits(self, name: str) -> bool:
        raise NotImplementedError

    def text(self, value: str) -> str:
        """A text constant. Hexadecimal, so no quote, backslash or newline ever reaches the client."""
        raise NotImplementedError

    def constant(self, constant: dict[str, Any]) -> str:
        kind, value = constant["type"], constant["value"]
        if kind == "text":
            return self.text(value)
        if kind == "boolean":
            return "TRUE" if value else "FALSE"
        if kind in ("integer", "decimal"):
            return f"({value})" if value.startswith("-") else value     # "- -5" would start a comment
        return f"CAST({self.text(value)} AS {self.moment_types[kind]})"

    moment_types: dict[str, str] = {}

    def same(self, left: str, right: str) -> str:
        """Equal, where two nulls are equal and one null is not."""
        raise NotImplementedError

    def exact(self, expression: str) -> str:
        """The expression as text that compares byte by byte."""
        raise NotImplementedError

    def exact_text(self, value: str) -> str:
        """A text constant to compare with ``exact``."""
        raise NotImplementedError

    def subtract(self, left: str, right: str) -> str:
        return f"({left} - {right})"

    def divide(self, left: str, right: str) -> str:
        raise NotImplementedError

    def round(self, value: str, digits: int) -> str:
        raise NotImplementedError

    def output(self, expression: str, column_type: str | None = None) -> str:
        """A value as text, so a large number keeps its digits."""
        raise NotImplementedError

    read_only = ""                         # opens a transaction that cannot write, for a file run by hand

    def limits(self, statement_ms: int, lock_ms: int) -> list[str]:
        """Statements that make the server itself stop a slow query. They run inside the read-only transaction."""
        raise NotImplementedError

    time_limit_codes: tuple[str, ...] = ()

    def stopped_by_limit(self, diagnostics: str) -> bool:
        """Whether the client's error output says that one of ``limits`` ended the statement."""
        return any(code in diagnostics for code in self.time_limit_codes)

    def is_moment(self, column_type: str) -> bool:
        """Whether a column of this type holds a date, with or without a time."""
        name = column_type.lower()
        return name == "date" or name.startswith(("timestamp", "datetime"))


class PostgreSQL(Dialect):
    name = "PostgreSQL"
    quote = '"'
    json_object = "json_build_object"
    fence = " OFFSET 0"
    moment_types = {"date": "date", "datetime": "timestamp"}
    # Without the search path, an operator that another user made in "public" can run its code with the reader's rights.
    read_only = ("-- Only built-in operators are used, so a type from an extension, such as citext, is compared as plain text.\n"
                 "BEGIN READ ONLY;\nSET LOCAL search_path = pg_catalog;\n")

    def fits(self, name: str) -> bool:
        return len(name.encode()) <= 63    # a longer name is cut without an error and could match another table

    def text(self, value: str) -> str:
        return f"convert_from(decode('{value.encode().hex()}','hex'),'UTF8')"

    def same(self, left: str, right: str) -> str:
        return f"({left} IS NOT DISTINCT FROM {right})"

    def exact(self, expression: str) -> str:
        return f'(({expression})::text COLLATE "C")'

    def exact_text(self, value: str) -> str:
        return self.text(value)

    def divide(self, left: str, right: str) -> str:
        return f"({left}::numeric / NULLIF({right}, 0))"     # integers would lose the fraction

    def round(self, value: str, digits: int) -> str:
        return f"ROUND(({value})::numeric, {digits})"

    def output(self, expression: str, column_type: str | None = None) -> str:
        return f"({expression})::text"

    def limits(self, statement_ms: int, lock_ms: int) -> list[str]:
        # The date style is a server setting too, and results must read the same everywhere.
        return [f"SET LOCAL statement_timeout = {int(statement_ms)}", f"SET LOCAL lock_timeout = {int(lock_ms)}",
                "SET LOCAL datestyle = 'ISO, YMD'"]

    time_limit_codes = ("ERROR:  57014", "ERROR:  55P03")


class MySQL(Dialect):
    name = "MySQL"
    quote = "`"
    namespace_is_database = True
    read_only = "START TRANSACTION READ ONLY;\n"
    json_object = "JSON_OBJECT"
    moment_types = {"date": "DATE", "datetime": "DATETIME(6)"}
    _binary_types = ("binary", "varbinary", "tinyblob", "blob", "mediumblob", "longblob")

    def fits(self, name: str) -> bool:
        return len(name) <= 64

    def text(self, value: str) -> str:
        # An introducer, not CONVERT: its result takes the column's collation instead of conflicting with it.
        return f"_utf8mb4 X'{value.encode().hex()}'"

    def same(self, left: str, right: str) -> str:
        return f"({left} <=> {right})"

    def exact(self, expression: str) -> str:
        return f"CAST(CONVERT({expression} USING utf8mb4) AS BINARY)"

    def exact_text(self, value: str) -> str:
        return f"X'{value.encode().hex()}'"

    def subtract(self, left: str, right: str) -> str:
        return f"(({left} + 0.0) - {right})"  # two unsigned integers fail when the result is negative

    def divide(self, left: str, right: str) -> str:
        return f"({left} / {right})"

    def round(self, value: str, digits: int) -> str:
        return f"ROUND({value}, {digits})"

    def output(self, expression: str, column_type: str | None = None) -> str:
        base = (column_type or "").lower().split("(", 1)[0].strip()
        if base in self._binary_types:
            return f"LOWER(HEX({expression}))"
        if base == "bit":
            expression = f"({expression} + 0)"
        return f"CAST({expression} AS CHAR)"

    def limits(self, statement_ms: int, lock_ms: int) -> list[str]:
        return [f"SET SESSION max_execution_time = {int(statement_ms)}", *self._lock_limits(lock_ms)]

    time_limit_codes = ("ERROR 3024 ", "ERROR 1969 ", "ERROR 1205 ")

    @staticmethod
    def _lock_limits(lock_ms: int) -> list[str]:
        seconds = max(1, -(-int(lock_ms) // 1000))
        return [f"SET SESSION lock_wait_timeout = {seconds}", f"SET SESSION innodb_lock_wait_timeout = {seconds}"]


class MariaDB(MySQL):
    name = "MariaDB"

    def limits(self, statement_ms: int, lock_ms: int) -> list[str]:
        return [f"SET SESSION max_statement_time = {int(statement_ms) / 1000:.3f}", *self._lock_limits(lock_ms)]


DIALECTS: dict[str, Dialect] = {"mysql": MySQL(), "mariadb": MariaDB(), "postgresql": PostgreSQL()}


def dialect_for(engine: str) -> Dialect:
    dialect = DIALECTS.get(engine)
    if dialect is None:
        supported = ", ".join(sorted(item.name for item in DIALECTS.values()))
        raise UnsupportedEngine(f"Data checks do not support this database engine. Supported engines: {supported}.")
    return dialect


# --- statements ----------------------------------------------------------------------------------------------------

def render_summary(check: Check, engine: str) -> str:
    """One JSON row: rows checked, bad rows, and what the kind and the time column add."""
    renderer = _Renderer(check, engine)
    dialect, parameters = renderer.dialect, renderer.check.parameters
    inner = [f"CASE WHEN {renderer.bad()} THEN 1 ELSE 0 END AS bad"]
    fields = ["'kind', 'summary'", "'rows_checked', COUNT(*)", "'bad_rows', COUNT(CASE WHEN r.bad = 1 THEN 1 END)"]
    if renderer.check.kind == "orphan" and parameters["soft_delete_column"]:
        inner.append(f"CASE WHEN {renderer.missing_parent()} THEN 1 ELSE 0 END AS missing")
        fields.append("'missing_parents', COUNT(CASE WHEN r.missing = 1 THEN 1 END)")
        fields.append("'soft_deleted_parents', COUNT(CASE WHEN r.bad = 1 AND r.missing = 0 THEN 1 END)")
    if parameters["time_column"]:
        inner.append(f"{renderer.column(ROW, parameters['time_column'])} AS seen")
        for field, function in (("earliest", "MIN"), ("latest", "MAX")):
            fields.append(f"'{field}', " + dialect.output(f"{function}(CASE WHEN r.bad = 1 THEN r.seen END)"))
    return (f"SELECT {dialect.json_object}({', '.join(fields)}) FROM "
            f"(SELECT {', '.join(inner)} FROM {renderer.source()} WHERE {renderer.scope()}{dialect.fence}) AS r")


def render_samples(check: Check, engine: str, primary_key: list[str], column_types: dict[str, str]) -> str:
    """Up to ``SAMPLE_LIMIT`` JSON rows with the primary key and the columns the check uses, every value as text.

    ``primary_key`` and ``column_types`` come from the live catalog. The types matter: a binary key is not text.
    """
    renderer = _Renderer(check, engine)
    dialect = renderer.dialect

    def values(names: list[str]) -> str:
        pairs = []
        for name in names:
            if name not in column_types:
                raise RenderError("The live catalog gives no type for a column of the check.")
            pairs.append(f"{dialect.text(name)}, {dialect.output(renderer.column(ROW, name), column_types[name])}")
        return f"{dialect.json_object}({', '.join(pairs)})"

    order = f" ORDER BY {', '.join(renderer.column(ROW, name) for name in primary_key)}" if primary_key else ""
    return (f"SELECT {dialect.json_object}('kind', 'sample', 'key', {values(primary_key)}, "
            f"'values', {values(renderer.check.target_columns())}) FROM {renderer.source()} "
            f"WHERE {renderer.scope()} AND {renderer.bad()}{order} LIMIT {SAMPLE_LIMIT}")


def render_file(check: Check, engine: str, primary_key: list[str]) -> str:
    """The check as a file a developer runs in their own client: the counts, then the first bad rows.

    A check that leaves the database open names none here either, so it runs in the database the client is connected to.
    """
    renderer = _Renderer(check, engine, connected=True)
    names = dict.fromkeys(primary_key + renderer.check.target_columns())
    order = f"\nORDER BY {', '.join(renderer.column(ROW, name) for name in primary_key)}" if primary_key else ""
    return (f"-- A data check from Developer Assistant for {renderer.dialect.name}. It only reads.\n"
            f"{renderer.dialect.read_only}\n"
            "-- 1. How many rows were checked, and how many are bad.\n"
            f"SELECT COUNT(*) AS rows_checked, COUNT(CASE WHEN r.bad = 1 THEN 1 END) AS bad_rows\n"
            f"FROM (SELECT CASE WHEN {renderer.bad()} THEN 1 ELSE 0 END AS bad\n"
            f"FROM {renderer.source()}\nWHERE {renderer.scope()}{renderer.dialect.fence}) AS r;\n\n"
            f"-- 2. The first {FILE_LIMIT} bad rows.\n"
            f"SELECT {', '.join(renderer.column(ROW, name) for name in names)}\n"
            f"FROM {renderer.source()}\nWHERE {renderer.scope()} AND {renderer.bad()}{order}\nLIMIT {FILE_LIMIT};\n\nROLLBACK;\n")


class _Renderer:
    def __init__(self, check: Check, engine: str, connected: bool = False):
        self.dialect = dialect_for(engine)
        self.connected = connected                     # an open namespace means the database of the connection
        self.check = parse_check(check.definition)     # never trust a Check that was built or changed by hand

    # tables and columns

    def table(self, namespace: str | None, name: str) -> str:
        if namespace is None and self.connected and self.dialect.namespace_is_database:
            return self.dialect.identifier(name)
        if namespace is None:
            raise RenderError("The check does not say which schema or database its tables are in.")
        return f"{self.dialect.identifier(namespace)}.{self.dialect.identifier(name)}"

    def column(self, alias: str, name: str) -> str:
        return f"{alias}.{self.dialect.identifier(name)}"

    def source(self) -> str:
        return f"{self.table(*self.check.table)} AS {ROW}"

    def scope(self, alias: str = ROW) -> str:
        """The rows the check is about."""
        return "(1 = 1)" if self.check.filter is None else self.expression(self.check.filter, alias)

    # what makes a row bad

    def bad(self) -> str:
        return getattr(self, "_bad_" + self.check.kind)()

    def _bad_orphan(self) -> str:
        soft_delete = self.check.parameters["soft_delete_column"]
        return self._no_parent(f" AND {self.column(PARENT, soft_delete)} IS NULL" if soft_delete else "")

    def missing_parent(self) -> str:
        return self._no_parent("")

    def _no_parent(self, extra: str) -> str:
        parameters = self.check.parameters
        given = [f"{self.column(ROW, name)} IS NOT NULL" for name in self.check.columns]
        link = " AND ".join(f"{self.column(PARENT, target)} = {self.column(ROW, name)}"
                            for name, target in zip(self.check.columns, parameters["target_columns"]))
        parent = self.table(parameters["target_namespace"], parameters["target_table"])
        return f"({' AND '.join(given)} AND NOT EXISTS (SELECT 1 FROM {parent} AS {PARENT} WHERE {link}{extra}))"

    def _bad_allowed_values(self) -> str:
        column = self.column(ROW, self.check.columns[0])
        values = self.check.parameters["values"]
        if values[0]["type"] == "text":
            allowed = ", ".join(self.dialect.exact_text(item["value"]) for item in values)
            return f"({self.dialect.exact(column)} NOT IN ({allowed}))"
        return f"({column} NOT IN ({', '.join(self.dialect.constant(item) for item in values)}))"

    def _bad_required_when(self) -> str:
        condition = self.expression(self.check.parameters["condition"])
        return f"({self.column(ROW, self.check.columns[0])} IS NULL AND {condition})"

    def _bad_order(self) -> str:
        first, second = (self.column(ROW, name) for name in self.check.columns)
        return f"({first} > {second})"

    def _bad_range(self) -> str:
        column = self.column(ROW, self.check.columns[0])
        sides = [f"{column} {sign} {self.dialect.constant(limit)}"
                 for sign, limit in (("<", self.check.parameters["minimum"]), (">", self.check.parameters["maximum"]))
                 if limit is not None]
        return f"({' OR '.join(sides)})"

    def _bad_aggregate_match(self) -> str:
        stored = self.column(ROW, self.check.columns[0])
        expected = self.expected()
        different = f"NOT {self.dialect.same(stored, expected)}"
        tolerance = self.check.parameters["tolerance"]
        if not tolerance["value"].strip("0."):
            return f"({different})"
        distance = f"ABS({self.dialect.subtract(stored, expected)}) > {self.dialect.constant(tolerance)}"
        return f"({different} AND COALESCE({distance}, TRUE))"     # one side null is a difference, not a distance

    def expected(self) -> str:
        """The value ``aggregate_match`` says the column should have."""
        return self.expression(self.check.parameters["expression"])

    def _bad_duplicate(self) -> str:
        # The database's own comparison decides, as it would in a unique index. A null never repeats a key.
        other = "d"
        keys = [self.column(other, name) for name in self.check.columns]
        rows = " AND ".join([self.scope(other)] + [f"{key} IS NOT NULL" for key in keys])
        row = ", ".join(self.column(ROW, name) for name in self.check.columns)
        return (f"(({row}) IN (SELECT {', '.join(keys)} FROM {self.table(*self.check.table)} AS {other} "
                f"WHERE {rows} GROUP BY {', '.join(keys)} HAVING COUNT(*) > 1))")

    # expressions

    def expression(self, node: dict[str, Any], alias: str = ROW) -> str:
        op = node["op"]
        if op == "column":
            return self.column(alias, node["name"])
        if op == "constant":
            return self.dialect.constant(node)
        if "child" in node:
            return self._aggregate(node)
        if op in ("=", "<>") and any(self._is_text(item) for item in node["args"]):
            left, right = (self._exact(item, alias) for item in node["args"])
            return f"({left} {op} {right})"
        parts = [self.expression(item, alias) for item in node["args"]]
        if op == "is_null":
            return f"({parts[0]} IS NULL)"
        if op == "is_not_null":
            return f"({parts[0]} IS NOT NULL)"
        if op == "not":
            return f"(NOT {parts[0]})"
        if op == "coalesce":
            return f"COALESCE({', '.join(parts)})"
        if op == "round":
            return self.dialect.round(parts[0], node["digits"])
        if op == "-":
            return self.dialect.subtract(*parts)
        if op == "/":
            return self.dialect.divide(*parts)
        return "(" + f" {op.upper()} ".join(parts) + ")"           # + * < <= > >= = <> and or

    def _aggregate(self, node: dict[str, Any]) -> str:
        child = next(item for item in self.check.parameters["children"] if item["name"] == node["child"])
        link = [f"{self.column(CHILD, name)} = {self.column(ROW, parent)}"
                for name, parent in zip(child["columns"], child["parent_columns"])]
        if child["filter"] is not None:
            link.append(self.expression(child["filter"], CHILD))
        argument = self.expression(node["args"][0], CHILD) if "args" in node else "*"
        return (f"(SELECT {node['op'].upper()}({argument}) FROM {self.table(child['namespace'], child['table'])} "
                f"AS {CHILD} WHERE {' AND '.join(link)})")

    @staticmethod
    def _is_text(node: dict[str, Any]) -> bool:
        return node["op"] == "constant" and node["type"] == "text"

    def _exact(self, node: dict[str, Any], alias: str) -> str:
        if self._is_text(node):
            return self.dialect.exact_text(node["value"])
        return self.dialect.exact(self.expression(node, alias))
