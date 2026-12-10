"""Laravel migrations from PHP facts — database/schema knowledge.

Converts ``database/migrations/*.php`` Blueprint calls into a normalized table
schema so answers know the *real* storage shape:

    {"table": "users", "columns": [
        {"name": "id", "type": "bigint", "nullable": False,
         "default": None, "unique": False, "indexed": False,
         "foreign": {"table": null, "column": null}},
        ...
    ]}

Reads the ``php-facts-4`` call sites (spec: language-fact-producers, rule 1):
``Schema::create/table('t', function (Blueprint $table) {...})`` and every
``$table->type('col')->modifier()`` call whose ``parent`` is that Schema call.
Handles the everyday Blueprint DSL:
    $table->id();  increments/bigIncrements, string(col, len), text,
    integer/bigInteger/unsignedBigInteger, boolean, decimal, float,
    dateTime/timestamp, foreignId(col)->constrained(), uuid, json,
    enum(col, [...]), softDeletes(), timestamps()
plus chain modifiers: nullable(), default(x), unique(), index(), after().

Only ``up()`` contributes state (``down()`` reverses it). Reversible
operations (dropIfExists/drop) are reported but do not contribute columns.

``parse_migration(facts, path)`` returns
``{"migration", "created": {table: {"columns": [...]}}, "drops", "renames":
[(table, old, new)], "drop_columns": [(table, column)]}``.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, argument, literal_str, literal_strings, short_name

MIGRATIONS_DIR = "database/migrations/"
_NUMERIC_TYPES = {
    "int", "mediumint", "smallint", "tinyint", "bigint",
    "int unsigned", "bigint unsigned", "tinyint unsigned",
    "decimal", "float", "double",
}
_TYPED_COLUMN_TYPES = {
    "id": "bigint",
    "increments": "int",
    "bigIncrements": "bigint",
    "mediumIncrements": "mediumint",
    "smallIncrements": "smallint",
    "tinyIncrements": "tinyint",
    "string": "varchar",
    "char": "char",
    "text": "text",
    "mediumText": "mediumtext",
    "longText": "longtext",
    "integer": "int",
    "tinyInteger": "tinyint",
    "smallInteger": "smallint",
    "mediumInteger": "mediumint",
    "bigInteger": "bigint",
    "unsignedInteger": "int unsigned",
    "unsignedBigInteger": "bigint unsigned",
    "unsignedTinyInteger": "tinyint unsigned",
    "float": "float",
    "double": "double",
    "decimal": "decimal",
    "boolean": "boolean",
    "date": "date",
    "dateTime": "datetime",
    "timestamp": "timestamp",
    "time": "time",
    "year": "year",
    "json": "json",
    "jsonb": "jsonb",
    "uuid": "uuid",
    "binary": "binary",
    "foreignId": "bigint unsigned",
    "foreignUuid": "uuid",
    "rememberToken": "varchar",
    "enum": "enum",
    "set": "set",
    "ipAddress": "varchar",
    "macAddress": "varchar",
    "geometry": "geometry",
}

Step = tuple[str, list[dict[str, Any]]]   # (modifier name, its arguments)


def _coerce_default(value: Any, col_type: str | None) -> Any:
    """Type-aware default coercion.

    Blueprint defaults are PHP literals; quoted ``'2'`` on an integer column
    should surface as ``2`` (not a string). Boolean columns coerce
    ``'0'/'1'/'true'/'false'``. Enum/string/text defaults stay untouched.
    """
    if value is None or not isinstance(value, str):
        return value
    if col_type == "boolean":
        low = value.lower()
        return {"true": True, "false": False, "1": True, "0": False}.get(low, value)
    if col_type in _NUMERIC_TYPES:
        try:
            return int(value)
        except ValueError:
            try:
                return float(value)
            except ValueError:
                return value
    return value


def _step(chain: list[Step], *names: str) -> Step | None:
    return next((step for step in chain if step[0] in names), None)


def _first_string(step: Step | None) -> str | None:
    return literal_str(argument(step[1], 0)) if step else None


def _default_value(chain: list[Step]) -> Any:
    step = _step(chain, "default")
    value = argument(step[1], 0) if step else None
    return value if isinstance(value, (str, int, float, bool)) else None


def _default_fk_table(column_name: str) -> str:
    if column_name.endswith("_id"):
        base = column_name[:-3]
    elif column_name.endswith("Id"):
        base = column_name[:-2]
    else:
        base = column_name
    return f"{base}s" if not base.endswith("s") else base


def _mk(
    name: str,
    col_type: str,
    chain: list[Step],
    nullable: bool = False,
    default: Any = None,
    force_ts: bool = False,
    foreign: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not force_ts:
        nullable = _step(chain, "nullable") is not None or nullable
        default = _coerce_default(_default_value(chain), col_type)
    return {
        "name": name,
        "type": col_type,
        "nullable": nullable,
        "default": default,
        "unique": _step(chain, "unique") is not None,
        "indexed": _step(chain, "index", "fullText", "spatialIndex") is not None,
        "primary": _step(chain, "primary") is not None or name == "id",
        "foreign": foreign,
    }


def _foreign(name: str, chain: list[Step]) -> dict[str, Any] | None:
    """``->constrained('t')`` / ``->references('c')->on('t')`` on a column definition."""
    constrained = _step(chain, "constrained")
    references = _step(chain, "references")
    if constrained is None and references is None:
        return None
    table = _first_string(constrained) or _default_fk_table(name)
    column = _first_string(references) if references else ("id" if constrained else None)
    on = _first_string(_step(chain, "on"))
    # ``references(...)->on(...)`` is explicit migration truth; the convention-based
    # table guess is only a fallback for ``constrained()`` without an argument.
    if on:
        table = on
    if not column and on:
        column = "id"
    return {"table": table, "column": column}


def _attach_foreign(columns: list[dict[str, Any]], col_name: str | None, chain: list[Step]) -> None:
    """``$table->foreign('user_id')->references('id')->on('users')`` — attach the FK by column name."""
    if not col_name:
        return
    on = _first_string(_step(chain, "on"))
    references = _first_string(_step(chain, "references"))
    foreign = {"table": on, "column": references or ("id" if on else None)}
    for column in columns:
        if column["name"] == col_name:
            column["foreign"] = foreign
            return
    columns.append(_mk(col_name, "bigint unsigned", chain, foreign=foreign))


def _columns(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Columns declared by the Blueprint calls of one Schema block, in source order."""
    columns: list[dict[str, Any]] = []
    for call in calls:
        method = str(call.get("name") or "")
        args = call.get("args") or []
        chain: list[Step] = [(str(s.get("name") or ""), s.get("args") or []) for s in call.get("chain") or []]
        if method in ("timestamps", "timestampsTz"):
            columns.append(_mk("created_at", "timestamp", chain, True, None, True))
            columns.append(_mk("updated_at", "timestamp", chain, True, None, True))
        elif method in ("softDeletes", "softDeletesTz"):
            columns.append(_mk("deleted_at", "timestamp", chain, True, None, True))
        elif method == "rememberToken":
            columns.append(_mk("remember_token", "varchar", chain, True, None, True))
        elif method == "foreign":
            _attach_foreign(columns, literal_str(argument(args, 0)), chain)
        elif method in _TYPED_COLUMN_TYPES:
            name = "id" if method == "id" else literal_str(argument(args, 0))
            if name:
                columns.append(_mk(name, _TYPED_COLUMN_TYPES[method], chain, foreign=_foreign(name, chain)))
    return columns


def _descendants(calls: list[dict[str, Any]], root_id: int) -> list[dict[str, Any]]:
    """Calls inside the closure argument of call ``root_id`` (at any depth), in source order."""
    by_id = {call.get("id"): call for call in calls}

    def inside(call: dict[str, Any]) -> bool:
        seen: set[Any] = set()
        parent = call.get("parent")
        while parent is not None and parent not in seen:
            if parent == root_id:
                return True
            seen.add(parent)
            parent = (by_id.get(parent) or {}).get("parent")
        return False

    return [call for call in calls if inside(call)]


def _up_calls(file: dict[str, Any]) -> list[dict[str, Any]]:
    """Calls of ``up()``; a legacy migration without classes contributes its top-level calls."""
    calls = sorted((c for c in file.get("calls") or [] if isinstance(c.get("id"), int)), key=lambda c: c["id"])
    has_up = any(m.get("name") == "up" for cls in file.get("classes") or [] for m in cls.get("methods") or [])
    if has_up:
        return [c for c in calls if str(c.get("scope") or "").endswith("::up")]
    return [c for c in calls if c.get("scope") is None] if not file.get("classes") else []


def parse_migration(facts: PhpFacts, path: str, name: str | None = None) -> dict[str, Any]:
    """One migration file's schema intent, from its facts.

    Only the ``up()`` method contributes state (``down()`` reverses it). Column
    renames/drops inside Schema blocks are reported so the collapser can apply
    them against earlier state — a renamed column is never a new column.
    """
    file = facts.file(path) or {}
    calls = _up_calls(file)
    created: dict[str, Any] = {}
    drops: list[str] = []
    renames: list[tuple[str, str, str]] = []
    drop_columns: list[tuple[str, str]] = []
    for call in calls:
        if call.get("kind") != "static" or short_name(call.get("class")) != "Schema":
            continue
        kind = call.get("name")
        table = literal_str(argument(call.get("args") or [], 0))
        if not table:
            continue
        if kind in ("dropIfExists", "drop"):
            drops.append(table)
            continue
        if kind not in ("create", "table"):
            continue
        body = [c for c in _descendants(calls, call["id"])
                if c.get("kind") == "method" and str(c.get("receiver") or "").startswith("var:")]
        for op in body:
            args = op.get("args") or []
            if op.get("name") == "renameColumn":
                old, new = literal_str(argument(args, 0)), literal_str(argument(args, 1))
                if old and new:
                    renames.append((table, old, new))
            elif op.get("name") == "dropColumn":
                values = [literal_strings(arg.get("value")) for arg in args]
                drop_columns += [(table, column) for found in values for column in found]
        columns = _columns(body)
        if kind == "create":
            if columns:
                created[table] = {"columns": columns}
        else:
            created.setdefault(table, {"columns": []})
            created[table]["columns"].extend(columns)
    return {
        "migration": name if name is not None else path.rsplit("/", 1)[-1],
        "created": created,
        "drops": drops,
        "renames": renames,
        "drop_columns": drop_columns,
    }


def parse_migrations(facts: PhpFacts, directory: str = MIGRATIONS_DIR) -> list[dict[str, Any]]:
    """Every migration directly in ``database/migrations``, in file-name order."""
    paths = sorted(str(f.get("path")) for f in facts.files()
                   if str(f.get("path") or "").startswith(directory)
                   and "/" not in str(f.get("path"))[len(directory):] and str(f.get("path")).endswith(".php"))
    return [parse_migration(facts, path) for path in paths]


# Eloquent-convention boilerplate columns (timestamps, soft deletes, tokens).
# Stripped here — the framework plugin owns its conventions, so consumers of
# the canonical schema never need to know about them.
_BOILERPLATE_COLS = {"created_at", "updated_at", "deleted_at", "remember_token"}


def collapse_migrations(migrations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize migration records into the canonical schema slice.

    Consumers of the profile expect the **canonical** shape — a flat, merged
    table list, not framework-specific migration intent:

        [{"table": "users", "columns": [{name, type, nullable, default,
          unique, indexed, foreign{table, column} | None}]}]

    Application order follows the migration list: ``drops`` remove a table,
    ``created``/``Schema::table`` add or extend columns. Eloquent boilerplate
    columns are dropped here (framework convention), not by the renderer.
    """
    tables: dict[str, dict[str, dict[str, Any]]] = {}
    order: list[str] = []
    for mig in migrations or []:
        for tname in mig.get("drops") or []:
            if tname in tables:
                del tables[tname]
                order.remove(tname)
        # Reversible column ops from THIS migration, applied to earlier state:
        # drops first, then renames, then column (re)definitions.
        for tname, col in mig.get("drop_columns") or []:
            if tname in tables:
                tables[tname].pop(col, None)
        for tname, old, new in mig.get("renames") or []:
            if tname not in tables or old not in tables[tname]:
                continue
            entry = tables[tname].pop(old)
            entry["name"] = new
            tables[tname][new] = entry
        for tname, info in (mig.get("created") or {}).items():
            cols = [c for c in info.get("columns") or [] if (c.get("name") or "?") not in _BOILERPLATE_COLS]
            if not cols:
                continue
            if tname not in tables:
                tables[tname] = {}
                order.append(tname)
            # Last definition of a column wins (update/->change() migrations
            # re-declare existing columns).
            for col in cols:
                tables[tname][col["name"]] = col
    return [
        {"table": name, "columns": list(tables[name].values())}
        for name in order
        if tables[name]
    ]
