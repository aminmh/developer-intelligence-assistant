"""The only source of SQL for data checks. It builds statements from a validated check and accepts no SQL text.

Everything an engine does differently is in its dialect class. Standard library only: the Runtime helper loads this
package by path and renders the SQL itself.

Detection uses no CTE and no window function, because MySQL 5.7 has neither. Each calculation over child rows is its
own correlated subquery, so two child tables on one parent never multiply each other's rows, and the same expression
can later guard a single row in an update.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from .model import Check, parse_check
from .repair import Repair, parse_repair

ROW, PARENT, CHILD = "t", "p", "c"        # aliases: the checked row, a referenced parent, a child row
SAMPLE_LIMIT = 20
FILE_LIMIT = 100                          # rows the downloaded query lists


UTC = ("UTC", "Etc/UTC", "+00:00")            # names of one time zone. GMT can be the winter time of London


# MySQL and MariaDB: the zone of the session. The server's own zone counts only as UTC, because its name is an abbreviation
# such as CST or +0330, which can mean several zones or none.
FIXED_ZONE = re.compile(r"[+-]\d{2}:\d{2}")       # never sets its clock back
SESSION_ZONE = "IF(@@session.time_zone <> 'SYSTEM', @@session.time_zone, IF(@@system_time_zone = 'UTC', 'UTC', 'SYSTEM'))"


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

    def sign(self, operator: str) -> str:
        """An operator as the statement writes it."""
        return operator

    def call(self, function: str) -> str:
        """The name of a function as the statement writes it."""
        return function

    def none_of(self, value: str, constants: list[str]) -> str:
        return f"({value} NOT IN ({', '.join(constants)}))"

    among = "IN"

    single = double = ""                   # the types that hold approximate numbers

    def precision(self, column_type: str) -> str | None:
        """How a type of approximate numbers stores them, or None for every other type."""
        return {self.single: "single", self.double: "double"}.get(_base(column_type))

    other_families: dict[str, str] = {}

    def family(self, column_type: str) -> str | None:
        """Types whose values can be copied to one another without a loss that nobody sees. None for a type without repairs."""
        if self.has_zone(column_type):
            return "zoned" if self.is_moment(column_type) else None
        if self.is_moment(column_type):
            return None if column_type.endswith("]") else "calendar"
        base = _base(column_type)
        return "number" if base in self.exact_numbers else "text" if base in self.text_types else self.other_families.get(base)

    def subtract(self, left: str, right: str) -> str:
        return f"({left} {self.sign('-')} {right})"

    def divide(self, left: str, right: str) -> str:
        raise NotImplementedError

    def round(self, value: str, digits: int) -> str:
        raise NotImplementedError

    def output(self, expression: str, column_type: str | None = None) -> str:
        """A value as text, so a large number keeps its digits."""
        raise NotImplementedError

    note = ""                              # a comment for a file that is run by hand

    def unless(self, condition: str, message: str) -> str:
        """A condition that is true, or ends the statement with the message."""
        raise NotImplementedError

    def hidden(self, tables: list[str]) -> str | None:
        """Whether the server hides rows of these tables from this user."""
        return None

    def other_zone(self, zones: list[str]) -> str:
        """Whether the session has none of these time zones."""
        raise NotImplementedError

    def set_zone(self, zone: str) -> str:
        raise NotImplementedError

    def has_zone(self, column_type: str) -> bool:
        """Whether a column of this type holds a point in time, which reads differently in each time zone."""
        raise NotImplementedError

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

    text_types: tuple[str, ...] = ()
    exact_numbers: tuple[str, ...] = ()

    def is_text(self, column_type: str) -> bool:
        return _base(column_type) in self.text_types

    def stored(self, expression: str, column_type: str) -> str:
        """The value as a column of this type would keep it."""
        raise NotImplementedError

    # --- the repair package

    moment = ""                            # the type of a point in time
    table_options = ""
    sequence = ""                          # the column that numbers the noted rows
    reads_updated_table = True             # whether a subquery of an update may read the table that it changes

    def declared(self, column: dict[str, Any]) -> str:
        """The exact type of a column of the live catalog, for a column that keeps copies of its values."""
        kind, collation = column["type"], column.get("collation") or []
        if "\\" in kind or ";" in kind or any(unicodedata.category(char) in ("Cc", "Zl", "Zp") for char in kind):
            raise RenderError("The type of a column has a name that cannot be used in a repair.")
        return kind + (f" COLLATE {'.'.join(self.identifier(name) for name in collation)}" if collation else "")

    def fill(self, notes: str, names: list[str], found: str, order: str, limit: int) -> list[str]:
        """Statements that store the found rows, numbered in the order of their key."""
        raise NotImplementedError

    def update_and_mark(self, source: str, column: str, value: str, notes: str, alias: str, mark: str, same_row: str,
                        condition: str, limit: int | None, untouched: list[str]) -> str:
        """One statement that sets the column and marks the noted row, or does neither. Above the limit it does nothing.

        ``untouched`` are columns that the database would set to the current time by itself. They keep their value."""
        raise NotImplementedError

    integers: dict[str, int] = {}

    def _if_in_range(self, expression: str, column_type: str, cast: str) -> str:
        """The cast value, or null for a number that the column cannot hold. A row without a value is left as it is."""
        fits = None if expression == "NULL" else self.in_range(expression, column_type)
        return f"(CASE WHEN {fits} THEN {cast} END)" if fits else cast

    def in_range(self, expression: str, column_type: str) -> str | None:
        """Whether a number fits the type. A cast of one that does not would end the whole statement."""
        base = _base(column_type)
        value, (at_least, at_most, below) = f"({expression})", map(self.sign, (">=", "<=", "<"))
        if base in self.integers:
            bits, unsigned = self.integers[base], "unsigned" in column_type.lower()
            low, high = (0, 2 ** bits - 1) if unsigned else (-2 ** (bits - 1), 2 ** (bits - 1) - 1)
            rounded = self.round(value, 0)
            return f"{rounded} {at_least} {f'({low})' if low else 0} AND {rounded} {at_most} {high}"
        digits = re.search(r"\((\d+)(?:,(\d+))?\)", column_type)
        if base not in self.exact_numbers or not digits:
            return None
        scale = int(digits[2] or 0)
        return f"{self.call('ABS')}({self.round(value, scale)}) {below} 1{'0' * (int(digits[1]) - scale)}"

    def kept(self, raw: str, stored: str, column_type: str) -> str | None:
        """Whether a column of this type keeps the value as it was given, or None when every value fits."""
        if self.is_text(column_type):
            length = re.search(r"\((\d+)\)", column_type)
            if _base(column_type) in ("char", "character"):
                # Such a column drops the spaces at the end, so a value with some is not kept.
                size = self.call("CHAR_LENGTH")
                return (f"{size}({raw}) {self.sign('<=')} {length[1] if length else 1} AND "
                        f"{size}({raw}) {self.sign('=')} {size}({self.call('RTRIM')}({raw}))")
            return f"{self.call('CHAR_LENGTH')}({raw}) {self.sign('<=')} {length[1]}" if length and _base(column_type) not in ("enum", "set") else None
        return f"{stored} {self.sign('=')} {raw}" if _base(column_type) in self.exact_numbers or self.is_moment(column_type) else None


class PostgreSQL(Dialect):
    """Every operator and function names its schema. Otherwise one that another user made in "public", for exactly the types
    of these columns, would be chosen and would run its code with the rights of whoever runs the statement."""

    name = "PostgreSQL"
    quote = '"'
    json_object = "pg_catalog.json_build_object"
    fence = " OFFSET 0"
    moment_types = {"date": "pg_catalog.date", "datetime": "timestamp"}
    text_types = ("text", "character varying", "character")
    integers = {"smallint": 16, "integer": 32, "bigint": 64}
    exact_numbers = (*integers, "numeric")

    def stored(self, expression: str, column_type: str) -> str:
        # The catalog writes the type, quoted where it has to be. A backslash could still start a client command.
        if "\\" in column_type or any(unicodedata.category(char) in ("Cc", "Zl", "Zp") for char in column_type):
            raise RenderError("The type of the column has a name that cannot be used in a repair.")
        cast = f"CAST({expression} AS {self._own(column_type)})"
        return self._if_in_range(expression, column_type, cast)

    # Words of the SQL standard. PostgreSQL reads them as its own types, whatever the search path says.
    _standard = {"bigint", "bit", "boolean", "character", "integer", "interval", "numeric", "real", "smallint", "time", "timestamp"}

    def _own(self, column_type: str) -> str:
        """The catalog names the schema of a type unless it is PostgreSQL's own."""
        plain = re.fullmatch(r"[a-z_][a-z0-9_]*(\[\])?", column_type)
        return f"pg_catalog.{column_type}" if plain and column_type.removesuffix("[]") not in self._standard else column_type

    def declared(self, column: dict[str, Any]) -> str:
        return super().declared({**column, "type": self._own(column["type"])})

    single, double = "real", "double precision"
    other_families = {"boolean": "boolean", "uuid": "uuid"}

    note = "-- Only built-in operators are used, so a type from an extension, such as citext, is compared as plain text.\n"

    def sign(self, operator: str) -> str:
        return f"OPERATOR(pg_catalog.{operator})"

    among = "OPERATOR(pg_catalog.=) ANY"

    def call(self, function: str) -> str:
        return f"pg_catalog.{function.lower()}"

    def none_of(self, value: str, constants: list[str]) -> str:
        return f"({value} {self.sign('<>')} ALL (ARRAY[{', '.join(constants)}]))"

    def unless(self, condition: str, message: str) -> str:
        # The cast fails when it meets the message, and PostgreSQL then shows it.
        return f"CAST(CASE WHEN {condition} THEN {self.text(message)} ELSE 'true' END AS boolean)"

    def hidden(self, tables: list[str]) -> str | None:
        return "(" + " OR ".join(f"pg_catalog.row_security_active({self.text(table)})" for table in tables) + ")"

    def other_zone(self, zones: list[str]) -> str:
        return self.none_of("pg_catalog.current_setting('TimeZone')", [self.text(zone) for zone in zones])

    def set_zone(self, zone: str) -> str:
        return f"SET TIME ZONE '{zone}'"

    def has_zone(self, column_type: str) -> bool:
        return column_type.lower().removesuffix("[]").endswith("with time zone")

    def fits(self, name: str) -> bool:
        return len(name.encode()) <= 63    # a longer name is cut without an error and could match another table

    def text(self, value: str) -> str:
        return f"pg_catalog.convert_from(pg_catalog.decode('{value.encode().hex()}','hex'),'UTF8')"

    def same(self, left: str, right: str) -> str:
        # IS NOT DISTINCT FROM looks for its "=" along the search path. Each side is read twice only when one is null.
        return f"COALESCE(({left} {self.sign('=')} {right}), {left} IS NULL AND {right} IS NULL)"

    def exact(self, expression: str) -> str:
        return f'(({expression})::pg_catalog.text COLLATE pg_catalog."C")'

    def exact_text(self, value: str) -> str:
        return self.text(value)

    def divide(self, left: str, right: str) -> str:
        # As numeric, because integers would lose the fraction. No result where the divisor is 0.
        return (f"(({left})::numeric {self.sign('/')} (CASE WHEN ({right})::numeric {self.sign('=')} 0::numeric THEN NULL "
                f"ELSE ({right})::numeric END))")

    def round(self, value: str, digits: int) -> str:
        return f"{self.call('ROUND')}(({value})::numeric, {digits})"

    def output(self, expression: str, column_type: str | None = None) -> str:
        return f"({expression})::pg_catalog.text"

    moment = "timestamp with time zone"
    sequence = "seq bigint NOT NULL PRIMARY KEY"

    def fill(self, notes: str, names: list[str], found: str, order: str, limit: int) -> list[str]:
        return [f"INSERT INTO {notes} (seq, {', '.join(names)})\nSELECT {self.call('ROW_NUMBER')}() OVER (ORDER BY {order}), {found.removeprefix('SELECT ')}\n"
                f"ORDER BY {order}\nLIMIT {limit}"]

    def update_and_mark(self, source: str, column: str, value: str, notes: str, alias: str, mark: str, same_row: str,
                        condition: str, limit: int | None, untouched: list[str]) -> str:
        guard = f"\n  AND (SELECT {self.call('COUNT')}(*) FROM {notes}) {self.sign('<=')} {limit}" if limit else ""
        return (f"WITH changed AS (\n  UPDATE {source} SET {column} = {value}\n  FROM {notes} AS {alias}\n"
                f"  WHERE {same_row}\n  AND {condition}{guard}\n  RETURNING {alias}.seq\n)\n"
                f"UPDATE {notes} AS {alias} SET applied_at = {mark} FROM changed WHERE {alias}.seq {self.sign('=')} changed.seq")

    def limits(self, statement_ms: int, lock_ms: int) -> list[str]:
        # The date style is a server setting too, and results must read the same everywhere.
        return [f"SET LOCAL statement_timeout = {int(statement_ms)}", f"SET LOCAL lock_timeout = {int(lock_ms)}",
                "SET LOCAL datestyle = 'ISO, YMD'"]

    time_limit_codes = ("ERROR:  57014", "ERROR:  55P03")


class MySQL(Dialect):
    name = "MySQL"
    quote = "`"
    namespace_is_database = True
    json_object = "JSON_OBJECT"
    moment_types = {"date": "DATE", "datetime": "DATETIME(6)"}
    text_types = ("char", "varchar", "tinytext", "text", "mediumtext", "longtext", "enum", "set")
    single, double = "float", "double"
    other_families = {"binary": "binary", "varbinary": "binary"}

    def family(self, column_type: str) -> str | None:
        return {"enum": "enum", "set": None}.get(_base(column_type), super().family(column_type))
    integers = {"tinyint": 8, "smallint": 16, "mediumint": 24, "int": 32, "bigint": 64}
    exact_numbers = ("decimal", *integers)
    moment = "datetime"
    sequence = "seq bigint NOT NULL AUTO_INCREMENT PRIMARY KEY"
    table_options = " ENGINE=InnoDB"
    reads_updated_table = False

    def unless(self, condition: str, message: str) -> str:
        # In strict mode the cast ends the statement with the message. Without it, the condition is false and nothing is found.
        return f"CAST(CASE WHEN {condition} THEN {self.text(message)} ELSE '1' END AS SIGNED) = 1"

    def other_zone(self, zones: list[str]) -> str:
        return self.none_of(SESSION_ZONE, [f"'{zone}'" for zone in zones])

    def set_zone(self, zone: str) -> str:
        return f"SET time_zone = '{'+00:00' if zone in UTC else zone}'"

    def has_zone(self, column_type: str) -> bool:
        return _base(column_type) == "timestamp"

    def fill(self, notes: str, names: list[str], found: str, order: str, limit: int) -> list[str]:
        # For the next transaction only. CREATE TABLE has just ended the one before, so this is allowed here.
        return ["SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
                f"INSERT INTO {notes} ({', '.join(names)})\n{found}\nORDER BY {order}\nLIMIT {limit}"]

    def update_and_mark(self, source: str, column: str, value: str, notes: str, alias: str, mark: str, same_row: str,
                        condition: str, limit: int | None, untouched: list[str]) -> str:
        guard = f"\nJOIN (SELECT COUNT(*) AS total FROM {notes}) AS g ON g.total <= {limit}" if limit else ""
        keep = "".join(f"{ROW}.{name} = {ROW}.{name}, " for name in untouched)
        return (f"UPDATE {source}\nJOIN {notes} AS {alias} ON {same_row}{guard}\n"
                f"SET {ROW}.{column} = {value}, {keep}{alias}.applied_at = {mark}\nWHERE {condition}")

    def stored(self, expression: str, column_type: str) -> str:
        base, unsigned = _base(column_type), "unsigned" in column_type.lower()
        digits = re.search(r"\((\d+)(?:,(\d+))?\)", column_type)
        if base == "float" and expression != "NULL":
            raise RenderError("A column of the type float does not keep the digits of a value, so a repair could not tell "
                              "whether it was applied. The check still finds the rows.")
        if base == "decimal":
            return self._if_in_range(expression, column_type, f"CAST({expression} AS DECIMAL({digits[1]},{digits[2] or 0}))")
        if base in self.integers:
            return self._if_in_range(expression, column_type, f"CAST(ROUND({expression}, 0) AS {'UNSIGNED' if unsigned else 'SIGNED'})")
        if base == "date":
            return f"CAST({expression} AS DATE)"
        if base in ("datetime", "timestamp"):
            return f"CAST({expression} AS DATETIME({digits[1] if digits else 0}))"
        if base in self.text_types and expression != "NULL":
            # MySQL 5.7 reads CASE ... IS NOT NULL as a number and then refuses the text, unless it is marked as text.
            return f"CONVERT({expression} USING utf8mb4)"
        return expression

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


def _base(column_type: str) -> str:
    """decimal(10,2) unsigned gives decimal, and character varying(20) gives character varying."""
    return re.split(r"\(| unsigned| zerofill", column_type.lower(), maxsplit=1)[0].strip()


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
    count, eq = dialect.call("COUNT"), dialect.sign("=")
    fields = ["'kind', 'summary'", f"'rows_checked', {count}(*)", f"'bad_rows', {count}(CASE WHEN r.bad {eq} 1 THEN 1 END)"]
    if renderer.check.kind == "orphan" and parameters["soft_delete_column"]:
        inner.append(f"CASE WHEN {renderer.missing_parent()} THEN 1 ELSE 0 END AS missing")
        fields.append(f"'missing_parents', {count}(CASE WHEN r.missing {eq} 1 THEN 1 END)")
        fields.append(f"'soft_deleted_parents', {count}(CASE WHEN r.bad {eq} 1 AND r.missing {eq} 0 THEN 1 END)")
    if parameters["time_column"]:
        inner.append(f"{renderer.column(ROW, parameters['time_column'])} AS seen")
        for field, function in (("earliest", "MIN"), ("latest", "MAX")):
            fields.append(f"'{field}', " + dialect.output(f"{dialect.call(function)}(CASE WHEN r.bad {eq} 1 THEN r.seen END)"))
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
    count, rows = render_detection(check, engine, primary_key)
    dialect = dialect_for(engine)
    return (f"-- A data check from Developer Assistant for {dialect.name}. It only reads.\n{dialect.note}\n"
            f"-- 1. How many rows were checked, and how many are bad.\n{count};\n\n"
            f"-- 2. The first {FILE_LIMIT} bad rows.\n{rows};\n")


def render_detection(check: Check, engine: str, primary_key: list[str], time_zone: str | None = None) -> list[str]:
    """The two statements of that file."""
    renderer = _Renderer(check, engine, connected=True, time_zone=time_zone)
    count, eq = renderer.dialect.call("COUNT"), renderer.dialect.sign("=")
    names = dict.fromkeys(primary_key + renderer.check.target_columns())
    order = f"\nORDER BY {', '.join(renderer.column(ROW, name) for name in primary_key)}" if primary_key else ""
    return [f"SELECT {count}(*) AS rows_checked, {count}(CASE WHEN r.bad {eq} 1 THEN 1 END) AS bad_rows\n"
            f"FROM (SELECT CASE WHEN {renderer.bad()} THEN 1 ELSE 0 END AS bad\n"
            f"FROM {renderer.source()}\nWHERE {renderer.scope()}{renderer.dialect.fence}) AS r",
            f"SELECT {', '.join(renderer.column(ROW, name) for name in names)}\n"
            f"FROM {renderer.source()}\nWHERE {renderer.scope()} AND {renderer.bad()}{order}\nLIMIT {FILE_LIMIT}"]


def render_preview(check: Check, repair: Repair, engine: str, primary_key: list[str], column_types: dict[str, str]) -> list[str]:
    """Two statements that write nothing: how many rows the repair would change, and up to ``SAMPLE_LIMIT`` of them.

    A row is changed only if that makes it right. A bad row that the rule has no value for, or whose new value would be
    bad too or not fit the column, is left and counted.
    """
    change = _Change(check, repair, engine, primary_key, column_types)
    dialect = change.renderer.dialect
    number, eq = dialect.call("COUNT"), dialect.sign("=")
    checked = f"(SELECT {number}(*) FROM {change.renderer.source()} WHERE {change.renderer.scope()})"
    count = (f"SELECT {dialect.json_object}('kind', 'preview', 'rows_checked', {checked}, 'bad_rows', {number}(*), "
             f"'rows_to_change', {number}(CASE WHEN r.mended {eq} 1 THEN 1 END)) "
             f"FROM (SELECT CASE WHEN {change.mended()} THEN 1 ELSE 0 END AS mended FROM {change.rows()}) AS r")
    key = ", ".join(f"{dialect.text(name)}, {dialect.output(change.renderer.column(ROW, name), column_types[name])}" for name in primary_key)
    order = ", ".join(change.renderer.column(ROW, name) for name in primary_key)
    kind = column_types[change.repair.column]
    samples = (f"SELECT {dialect.json_object}('kind', 'sample', 'key', {dialect.json_object}({key}), "
               f"'old', {dialect.output(change.old, kind)}, 'new', {dialect.output(change.new, kind)}) "
               f"FROM {change.rows()} WHERE {change.mended()} ORDER BY {order} LIMIT {SAMPLE_LIMIT}")
    return [count, samples]


class _Change:
    """The bad rows with their new value, and which of them the new value makes right."""

    def __init__(self, check: Check, repair: Repair, engine: str, primary_key: list[str], column_types: dict[str, str],
                 connected: bool = False, updating: bool = False, new: str | None = None, time_zone: str | None = None):
        """``new`` is where an update finds the new value, instead of calculating the column of ``rows``."""
        self.options = {"connected": connected, "updating": updating, "time_zone": time_zone}
        self.engine, self.renderer = engine, _Renderer(check, engine, **self.options)
        renderer = self.renderer
        self.repair = parse_repair(repair.definition, renderer.check)
        self.kind = column_types[self.repair.column]
        self.columns = list(dict.fromkeys([*primary_key, *renderer.check.target_columns(), *filter(None, [self.repair.source])]))
        name = "dia_new"
        while name in self.columns:
            name += "_"
        self.name = renderer.dialect.identifier(name)
        self.old, self.new = renderer.column(ROW, self.repair.column), new or f"{ROW}.{self.name}"

    def value(self) -> str:
        """The new value before the column's type rounds or cuts it."""
        renderer, definition = self.renderer, self.repair.definition
        if self.repair.rule == "set_null":
            return "NULL"
        if self.repair.rule == "set_value":
            return renderer.dialect.constant(definition["value"])
        if self.repair.rule == "set_column":
            return renderer.column(ROW, definition["source"])
        if self.repair.rule == "recalculate":
            return renderer.expression(renderer.check.parameters["expression"])
        column, dialect = renderer.column(ROW, self.repair.column), renderer.dialect
        cases = " ".join(
            "WHEN " + (f"{dialect.exact(column)} {dialect.sign('=')} {dialect.exact_text(pair['from']['value'])}" if pair["from"]["type"] == "text"
                       else f"{column} {dialect.sign('=')} {dialect.constant(pair['from'])}") + f" THEN {dialect.constant(pair['to'])}"
            for pair in definition["mapping"])
        return f"(CASE {cases} END)"

    def rows(self) -> str:
        """The bad rows as a table with the alias of the checked row, so every other expression reads them unchanged."""
        renderer = self.renderer
        names = ", ".join(renderer.column(ROW, name) for name in self.columns)
        return (f"(SELECT {names}, {renderer.dialect.stored(self.value(), self.kind)} AS {self.name} FROM {renderer.source()} "
                f"WHERE {renderer.scope()} AND {renderer.bad()}) AS {ROW}")

    def mended(self) -> str:
        dialect, raw = self.renderer.dialect, self.value()
        conditions = []
        if self.repair.rule != "set_null":
            conditions.append(f"{self.new} IS NOT NULL")
            if self.repair.rule != "recalculate":          # a calculated value is rounded as the column always rounds it
                conditions.append(dialect.kept(raw, self.new, self.kind))
        # A text constant keeps its own collation only as a constant, so the comparison reads that and not the column.
        after = _Renderer(self.renderer.check, self.engine, **self.options, replaced={self.repair.column: raw if dialect.is_text(self.kind) else self.new})
        conditions.append(f"CASE WHEN {after.bad()} THEN 0 ELSE 1 END {dialect.sign('=')} 1")
        return "(" + " AND ".join(filter(None, conditions)) + ")"

    def holds(self, same: Any) -> str:
        """For an update: the row is still bad, and the rule still gives the noted value, which still makes it right."""
        renderer = self.renderer
        again = renderer.dialect.stored(self.value(), self.kind)
        return f"{renderer.scope()} AND {renderer.bad()} AND {same(again, self.new)} AND {self.mended()}"


class _Renderer:
    def __init__(self, check: Check, engine: str, connected: bool = False, updating: bool = False,
                 replaced: dict[str, str] | None = None, time_zone: str | None = None):
        self.time_zone = time_zone                     # the one of the preview, where the result depends on it
        self.updating = updating                       # the statement changes the checked table
        self.replaced = replaced or {}                 # expressions that stand in for columns of the checked row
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
        if alias == ROW and name in self.replaced:
            return self.replaced[name]
        return f"{alias}.{self.dialect.identifier(name)}"

    def source(self) -> str:
        return f"{self.table(*self.check.table)} AS {ROW}"

    def scope(self, alias: str = ROW) -> str:
        """The rows the check is about."""
        rows = "TRUE" if self.check.filter is None else self.expression(self.check.filter, alias)
        return " AND ".join([*(self.guards() if alias == ROW and self.connected else []), rows])

    def guards(self, zone: bool = True) -> list[str]:
        """What has to be true where a developer runs a file, or its statements would find other rows than the preview."""
        hidden = self.dialect.hidden([self.table(*table) for table in self.check.references()])
        found = []
        if hidden:
            found.append(self.dialect.unless(hidden, "Row security hides rows from this user. Run this as a user who sees all rows."))
        if zone and self.time_zone:
            zones = list(UTC) if self.time_zone in UTC else [self.time_zone]
            found.append(self.dialect.unless(self.dialect.other_zone(zones), f"Run this first: {self.dialect.set_zone(self.time_zone)}"))
        return found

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
        link = " AND ".join(f"{self.column(PARENT, target)} {self.dialect.sign('=')} {self.column(ROW, name)}"
                            for name, target in zip(self.check.columns, parameters["target_columns"]))
        parent = self.table(parameters["target_namespace"], parameters["target_table"])
        if (self.updating and not self.dialect.reads_updated_table
                and (parameters["target_namespace"], parameters["target_table"]) == self.check.table):
            # A table that refers to itself. DISTINCT makes the server read a copy, which an update may do.
            read = [*parameters["target_columns"], *filter(None, [parameters["soft_delete_column"]])]
            parent = f"(SELECT DISTINCT {', '.join(self.dialect.identifier(name) for name in read)} FROM {parent})"
        return f"({' AND '.join(given)} AND NOT EXISTS (SELECT 1 FROM {parent} AS {PARENT} WHERE {link}{extra}))"

    def _bad_allowed_values(self) -> str:
        column = self.column(ROW, self.check.columns[0])
        values = self.check.parameters["values"]
        if values[0]["type"] == "text":
            return self.dialect.none_of(self.dialect.exact(column), [self.dialect.exact_text(item["value"]) for item in values])
        return self.dialect.none_of(column, [self.dialect.constant(item) for item in values])

    def _bad_required_when(self) -> str:
        condition = self.expression(self.check.parameters["condition"])
        return f"({self.column(ROW, self.check.columns[0])} IS NULL AND {condition})"

    def _bad_order(self) -> str:
        first, second = (self.column(ROW, name) for name in self.check.columns)
        return f"({first} {self.dialect.sign('>')} {second})"

    def _bad_range(self) -> str:
        column = self.column(ROW, self.check.columns[0])
        sides = [f"{column} {self.dialect.sign(sign)} {self.dialect.constant(limit)}"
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
        distance = f"{self.dialect.call('ABS')}({self.dialect.subtract(stored, expected)}) {self.dialect.sign('>')} {self.dialect.constant(tolerance)}"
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
        among = self.dialect.among
        return (f"(({row}) {among} (SELECT {', '.join(keys)} FROM {self.table(*self.check.table)} AS {other} "
                f"WHERE {rows} GROUP BY {', '.join(keys)} HAVING {self.dialect.call('COUNT')}(*) {self.dialect.sign('>')} 1))")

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
            return f"({left} {self.dialect.sign(op)} {right})"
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
        joint = op.upper() if op in ("and", "or") else self.dialect.sign(op)
        return "(" + f" {joint} ".join(parts) + ")"                # + * < <= > >= = <> and or

    def _aggregate(self, node: dict[str, Any]) -> str:
        child = next(item for item in self.check.parameters["children"] if item["name"] == node["child"])
        link = [f"{self.column(CHILD, name)} {self.dialect.sign('=')} {self.column(ROW, parent)}"
                for name, parent in zip(child["columns"], child["parent_columns"])]
        if child["filter"] is not None:
            link.append(self.expression(child["filter"], CHILD))
        argument = self.expression(node["args"][0], CHILD) if "args" in node else "*"
        return (f"(SELECT {self.dialect.call(node['op'].upper())}({argument}) FROM {self.table(child['namespace'], child['table'])} "
                f"AS {CHILD} WHERE {' AND '.join(link)})")

    @staticmethod
    def _is_text(node: dict[str, Any]) -> bool:
        return node["op"] == "constant" and node["type"] == "text"

    def _exact(self, node: dict[str, Any], alias: str) -> str:
        if self._is_text(node):
            return self.dialect.exact_text(node["value"])
        return self.dialect.exact(self.expression(node, alias))
