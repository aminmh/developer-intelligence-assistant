"""The check model refuses anything that is not a check, and the renderer keeps every name and constant as data."""
import copy
import re
import subprocess
import sys
from pathlib import Path

import pytest

from data_checks.model import KINDS, Check, CheckError, parse_check
from data_checks.sql import DIALECTS, RenderError, UnsupportedEngine, dialect_for, render_file, render_samples, render_summary

ENGINES = sorted(DIALECTS)
MYSQL_FAMILY = ["mariadb", "mysql"]


def column(name):
    return {"op": "column", "name": name}


def constant(kind, value):
    return {"op": "constant", "type": kind, "value": value}


def text(value):
    return {"type": "text", "value": value}


def total(child, *args):
    return {"op": "sum", "child": child, "args": list(args)}


def plain(sql):
    """PostgreSQL's statement without the schema of its functions and operators."""
    named = re.sub(r"OPERATOR\(pg_catalog\.([^)]+)\)", r"\1", sql)
    return re.sub(r"pg_catalog\.(\w+)", lambda match: match[1].upper(), named)


ITEMS = {"name": "items", "table": "order_items", "columns": ["order_id"], "parent_columns": ["id"]}
PAYMENTS = {"name": "payments", "table": "payments", "columns": ["order_id"], "parent_columns": ["id"]}
LINES = total("items", {"op": "*", "args": [column("quantity"), column("unit_price")]})

EXAMPLES = {
    "orphan": (["customer_id"], {"target_table": "customers", "target_columns": ["id"]}),
    "allowed_values": (["status"], {"values": [text("paid"), text("open")]}),
    "required_when": (["paid_at"], {"condition": {"op": "=", "args": [column("status"), constant("text", "paid")]}}),
    "order": (["starts_at", "ends_at"], {}),
    "range": (["discount"], {"minimum": {"type": "integer", "value": 0}, "maximum": {"type": "decimal", "value": "99.5"}}),
    "aggregate_match": (["total"], {"children": [ITEMS], "expression": {"op": "-", "args": [LINES, column("discount")]}}),
    "duplicate": (["customer_id", "number"], {}),
}


def definition(kind="allowed_values", **changes):
    columns, parameters = EXAMPLES[kind]
    return copy.deepcopy({"kind": kind, "namespace": "shop", "table": "orders", "columns": columns,
                          "parameters": parameters, "filter": None, **changes})


def summary(engine, kind="allowed_values", **changes):
    return render_summary(parse_check(definition(kind, **changes)), engine)


# --- model ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", EXAMPLES)
def test_a_check_that_leaves_the_database_open_is_the_same_check_in_each(kind):
    check = parse_check(definition(kind, namespace=None))
    for name in ("shop", "shop_staging"):
        chosen = check.in_database(name)
        assert chosen.digest() == parse_check(definition(kind, namespace=name)).digest()
        assert {namespace for namespace, _ in chosen.references()} == {name}
    named = parse_check(definition(kind))
    assert named.in_database("other") is named
    with pytest.raises(RenderError):
        render_summary(check, "mysql")


def test_a_check_that_leaves_the_database_open_names_no_other_one():
    orphan = {"target_table": "customers", "target_columns": ["id"], "target_namespace": "shop"}
    children = {**EXAMPLES["aggregate_match"][1], "children": [{**ITEMS, "namespace": "shop"}]}
    for changes in (definition("orphan", namespace=None, columns=["customer_id"], parameters=orphan),
                    definition("aggregate_match", namespace=None, parameters=children)):
        with pytest.raises(CheckError, match="left out"):
            parse_check(changes)
    incomplete = definition()
    del incomplete["namespace"]
    with pytest.raises(CheckError, match="namespace"):
        parse_check(incomplete)


def test_the_examples_cover_every_kind():
    assert set(EXAMPLES) == set(KINDS)
    for kind in KINDS:
        check = parse_check(definition(kind))
        assert parse_check(check.definition) == check


@pytest.mark.parametrize("engine", ENGINES)
def test_count_without_an_argument_counts_child_rows(engine):
    parameters = {"children": [ITEMS], "expression": {"op": "count", "child": "items"}}
    check = parse_check(definition("aggregate_match", parameters=parameters))
    assert parse_check(check.definition) == check
    assert "(SELECT COUNT(*) FROM" in plain(render_summary(check, engine))


def test_the_digest_follows_the_meaning_and_not_the_spelling():
    first = definition("range")
    second = {key: first[key] for key in reversed(first)}
    second["parameters"]["minimum"] = {"value": "0", "type": "integer"}
    del second["filter"]
    assert parse_check(first).digest() == parse_check(second).digest()
    assert parse_check(first).digest() != parse_check(definition("range", table="invoices")).digest()


@pytest.mark.parametrize("changes", [
    {"kind": "sql"}, {"kind": ["orphan"]}, {"sql": "SELECT 1"}, {"table": ""}, {"table": 7}, {"table": "\ud800"},
    {"columns": []}, {"columns": ["a", "b"]}, {"columns": "status"},
    {"parameters": {"values": []}}, {"parameters": {"values": ["paid"]}}, {"parameters": {"values": [text("a\0b")]}},
    {"parameters": {"values": [text("paid"), {"type": "integer", "value": 1}]}},
    {"parameters": {"values": [text("paid")], "where": "1=1"}},
    {"filter": "1=1"}, {"filter": column("status")}, {"filter": {"op": "=", "args": [column("a")]}},
    {"filter": {"op": "=", "args": [column("a"), {"op": "sleep", "args": [constant("integer", 9)]}]}},
    {"filter": {"op": "=", "args": [column("a"), {"op": "raw", "sql": "1"}]}},
    {"filter": {"op": "=", "args": [column("a"), {"op": "is_null", "args": [column("b")]}]}},
    {"filter": {"op": "=", "args": [column("a"), total("items", column("b"))]}},
])
def test_anything_outside_the_model_is_refused(changes):
    with pytest.raises(CheckError):
        parse_check({**definition(), **changes})


@pytest.mark.parametrize("kind,value", [
    ("integer", "1; DROP TABLE x"), ("integer", "1.5"), ("integer", True), ("integer", "１"), ("integer", "1\n"),
    ("decimal", 0.1), ("decimal", "1e9"), ("decimal", "NaN"), ("boolean", "true"),
    ("date", "2026-13-01"), ("datetime", "2026-01-01T00:00:00+01:00"), ("json", "{}"),
])
def test_a_constant_must_match_its_type(kind, value):
    with pytest.raises(CheckError):
        parse_check(definition(parameters={"values": [{"type": kind, "value": value}]}))


@pytest.mark.parametrize("parameters", [
    {"children": [ITEMS], "expression": column("discount")},
    {"children": [ITEMS, ITEMS], "expression": LINES},
    {"children": [ITEMS], "expression": total("payments", column("amount"))},
    {"children": [ITEMS], "expression": total("items", total("items", column("quantity")))},
    {"children": [ITEMS], "expression": LINES, "tolerance": {"type": "decimal", "value": "-1"}},
])
def test_a_calculation_uses_each_declared_child_and_never_nests(parameters):
    with pytest.raises(CheckError):
        parse_check(definition("aggregate_match", parameters=parameters))


def test_a_deep_or_long_expression_is_refused():
    deep = {"op": "is_null", "args": [column("a")]}
    for _ in range(30):
        deep = {"op": "not", "args": [deep]}
    row = {"op": "and", "args": [{"op": "is_null", "args": [column("a")]}] * 20}
    for expression in (deep, {"op": "or", "args": [row] * 20}):
        with pytest.raises(CheckError, match="too long or too deeply nested"):
            parse_check(definition(filter=expression))


def test_references_name_every_table_and_column_the_check_uses():
    child = {**ITEMS, "filter": {"op": "is_null", "args": [column("cancelled_at")]}}
    check = parse_check(definition(
        "aggregate_match", filter={"op": "is_not_null", "args": [column("placed_at")]},
        parameters={"children": [child], "expression": {"op": "-", "args": [LINES, column("discount")]},
                    "time_column": "updated_at"}))
    assert check.references() == {
        ("shop", "orders"): ["total", "discount", "placed_at", "id", "updated_at"],
        ("shop", "order_items"): ["order_id", "cancelled_at", "quantity", "unit_price"],
    }
    orphan = parse_check(definition("orphan", parameters={
        "target_table": "customers", "target_columns": ["id"], "soft_delete_column": "deleted_at"}))
    assert orphan.references()[("shop", "customers")] == ["id", "deleted_at"]


# --- names and constants stay data ---------------------------------------------------------------------------------

HOSTILE_TEXT = "x'; DROP TABLE orders; -- \\! id\n\"`$$ é"


@pytest.mark.parametrize("engine", ENGINES)
def test_a_hostile_constant_appears_only_as_hexadecimal(engine):
    condition = {"op": "=", "args": [column("status"), constant("text", HOSTILE_TEXT)]}
    for sql in (summary(engine, parameters={"values": [text(HOSTILE_TEXT)]}), summary(engine, filter=condition)):
        assert HOSTILE_TEXT.encode().hex() in sql
        assert not re.search(r"DROP|;|\\|\n|--|é", sql)


@pytest.mark.parametrize("engine", ENGINES)
def test_a_quote_or_semicolon_in_a_name_stays_inside_the_quotes(engine):
    quote = DIALECTS[engine].quote
    name = f"a{quote}; DROP TABLE x"
    quoted = f"{quote}a{quote * 2}; DROP TABLE x{quote}"
    sql = summary(engine, table=name, columns=[name])
    assert sql.count(quoted) == 2
    assert "DROP" not in sql.replace(quoted, "")


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("name", ["a\\b", "a\0b", "a\nb", "a\rb", "a\x7fb", "a\x85b", "a\u2028b", "a" * 65])
def test_an_unsafe_name_is_refused_wherever_it_stands(engine, name):
    parameters = {"target_table": "customers", "target_columns": ["id"]}
    for changes in ({"table": name}, {"namespace": name}, {"columns": [name]},
                    {"parameters": {**parameters, "target_table": name}},
                    {"parameters": {**parameters, "soft_delete_column": name}},
                    {"filter": {"op": "is_null", "args": [column(name)]}}):
        with pytest.raises(RenderError):
            summary(engine, "orphan", **changes)


def test_a_name_postgresql_would_cut_is_refused():
    with pytest.raises(RenderError):
        summary("postgresql", table="é" * 32)
    assert "é" * 32 in summary("mysql", table="é" * 32)


def test_a_check_built_by_hand_is_validated_again():
    raw = parse_check(definition()).definition
    with pytest.raises(CheckError):
        render_summary(Check({**raw, "filter": "1=1) --"}), "mysql")


def test_an_unknown_engine_names_the_supported_ones():
    with pytest.raises(UnsupportedEngine, match="MariaDB, MySQL, PostgreSQL"):
        dialect_for("sqlite")


@pytest.mark.parametrize("engine", ENGINES)
def test_a_negative_number_never_starts_a_comment(engine):
    minus = {"op": "-", "args": [column("a"), constant("integer", -5)]}
    sql = summary(engine, filter={"op": ">", "args": [minus, constant("decimal", "-0.5")]})
    assert "--" not in sql and "(-5)" in sql and "(-0.5)" in sql


# --- meaning -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("kind", KINDS)
def test_each_statement_is_one_select_without_newer_syntax(engine, kind):
    check = parse_check(definition(kind))
    types = {name: "int" for name in ["id", *check.target_columns()]}
    for sql in (render_summary(check, engine), render_samples(check, engine, ["id"], types)):
        assert sql.startswith("SELECT ") and ";" not in sql
        assert sql.count("(") == sql.count(")")
        assert not re.search(r"\b(WITH|OVER|UPDATE|INSERT|DELETE|INTO)\b", sql)


@pytest.mark.parametrize("engine", ENGINES)
def test_two_child_tables_are_calculated_apart(engine):
    parameters = {"children": [ITEMS, PAYMENTS],
                  "expression": {"op": "-", "args": [LINES, total("payments", column("amount"))]}}
    sql = summary(engine, "aggregate_match", parameters=parameters)
    assert "JOIN" not in sql
    # PostgreSQL's null-safe comparison names each side twice.
    assert len(set(re.findall(r"\(SELECT SUM\(.*?FROM \S+", plain(sql)))) == 2


@pytest.mark.parametrize("engine,operator", [("mysql", "<=>"), ("mariadb", "<=>"), ("postgresql", "COALESCE((")])
def test_a_stored_value_is_compared_null_safe(engine, operator):
    assert operator in summary(engine, "aggregate_match")
    parameters = {**EXAMPLES["aggregate_match"][1], "tolerance": {"type": "decimal", "value": "0.01"}}
    assert re.search(r"COALESCE\(ABS\(.*\) > 0\.01, TRUE\)", plain(summary(engine, "aggregate_match", parameters=parameters)))


@pytest.mark.parametrize("engine", ENGINES)
def test_text_is_compared_by_bytes(engine):
    exact = "AS BINARY)" if engine in MYSQL_FAMILY else 'COLLATE pg_catalog."C"'
    assert exact in summary(engine)
    assert exact in summary(engine, filter={"op": "<>", "args": [constant("text", "paid"), column("status")]})
    assert exact not in summary(engine, parameters={"values": [{"type": "integer", "value": 1}]})


@pytest.mark.parametrize("engine", ENGINES)
def test_soft_deleted_parents_are_counted_apart(engine):
    parameters = {**EXAMPLES["orphan"][1], "soft_delete_column": "deleted_at"}
    sql = summary(engine, "orphan", parameters=parameters)
    assert "'missing_parents'" in sql and "'soft_deleted_parents'" in sql
    assert "missing_parents" not in summary(engine, "orphan")


@pytest.mark.parametrize("engine", ENGINES)
def test_samples_hold_the_key_and_used_columns_as_text(engine):
    check = parse_check(definition("range"))
    sql = render_samples(check, engine, ["id"], {"id": "bigint", "discount": "decimal(20,4)", "secret": "text"})
    assert "secret".encode().hex() not in sql and "secret" not in sql
    assert sql.count("::pg_catalog.text" if engine == "postgresql" else "AS CHAR)") == 2
    assert sql.endswith("LIMIT 20")
    with pytest.raises(RenderError):
        render_samples(check, engine, ["id"], {"id": "bigint"})


@pytest.mark.parametrize("engine", MYSQL_FAMILY)
def test_a_binary_key_is_shown_as_hexadecimal(engine):
    sql = render_samples(parse_check(definition("range")), engine, ["id"], {"id": "binary(16)", "discount": "int"})
    assert "LOWER(HEX(t.`id`))" in sql


@pytest.mark.parametrize("engine,limit", [
    ("mysql", "SET SESSION max_execution_time = 10000"), ("mariadb", "SET SESSION max_statement_time = 10.000"),
    ("postgresql", "SET LOCAL statement_timeout = 10000"),
])
def test_the_server_itself_stops_a_slow_statement(engine, limit):
    assert limit in dialect_for(engine).limits(10_000, 2_000)


def test_the_package_loads_by_path_with_the_standard_library_only():
    folder = Path(__file__).resolve().parent.parent / "data_checks"
    script = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('dia_data_checks', sys.argv[1] + '/__init__.py',"
        " submodule_search_locations=[sys.argv[1]])\n"
        "package = sys.modules['dia_data_checks'] = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(package)\n"
        "from dia_data_checks import model, sql\n"
        "check = model.parse_check({'kind': 'duplicate', 'namespace': 's', 'table': 't', 'columns': ['c']})\n"
        "print(sql.render_summary(check, 'mysql'))\n"
    )
    done = subprocess.run([sys.executable, "-I", "-S", "-c", script, str(folder)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "HAVING COUNT(*) > 1" in done.stdout


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("kind", KINDS)
def test_the_file_counts_and_lists_and_does_nothing_else(kind, engine):
    columns, parameters = EXAMPLES[kind]
    check = parse_check({"kind": kind, "namespace": "shop", "table": "orders", "columns": columns, "parameters": parameters})
    sql = render_file(check, engine, ["id"])
    statements = [part for part in re.sub(r"(?m)^--.*$", "", sql).split(";") if part.strip()]
    count, rows = (part.strip() for part in statements)
    # No statement that would end a transaction the developer has open.
    assert count.startswith("SELECT ") and rows.startswith("SELECT ")
    quote = dialect_for(engine).quote
    assert f"ORDER BY t.{quote}id{quote}\nLIMIT 100" in rows


def test_a_file_for_an_open_database_names_none():
    check = parse_check({"kind": "orphan", "namespace": None, "table": "orders", "columns": ["customer_id"],
                         "parameters": {"target_table": "customers", "target_columns": ["id"]}})
    for engine in MYSQL_FAMILY:
        sql = render_file(check, engine, [])
        assert "FROM `orders` AS t" in sql and "FROM `customers` AS p" in sql and "ORDER BY" not in sql
        with pytest.raises(RenderError):
            render_summary(check, engine)          # what the helper runs always names its database
    with pytest.raises(RenderError):
        render_file(check, "postgresql", [])


def test_a_name_cannot_leave_its_quotes_or_its_line_in_a_file():
    definition = {"kind": "duplicate", "namespace": None, "table": "a`; DROP TABLE b", "columns": ["c"]}
    assert "FROM `a``; DROP TABLE b` AS t" in render_file(parse_check(definition), "mysql", [])
    for name in ("a\nb", "a\\! ls"):
        with pytest.raises(RenderError):
            render_file(parse_check({**definition, "table": "t"}), "mysql", [name])


@pytest.mark.parametrize("kind", KINDS)
def test_postgresql_uses_only_operators_and_functions_of_the_database_itself(kind):
    """Another user can make an operator or a function for exactly the types of these columns, and it would run with our rights."""
    columns, parameters = EXAMPLES[kind]
    condition = {"op": "and", "args": [{"op": "=", "args": [column("status"), constant("text", "x")]}, {"op": ">=", "args": [
        {"op": "round", "args": [{"op": "/", "args": [column("a"), column("b")]}], "digits": 1}, constant("decimal", "0.5")]}]}
    check = parse_check({"kind": kind, "namespace": "shop", "table": "orders", "columns": columns, "parameters": parameters, "filter": condition})
    types = {name: "numeric" for name in check.target_columns()} | {"id": "bigint"}
    for sql in (render_summary(check, "postgresql"), render_samples(check, "postgresql", ["id"], types), render_file(check, "postgresql", ["id"])):
        rest = re.sub(r"(?m)^--.*$|'[^']*'|OPERATOR\(pg_catalog\.[^)]+\)|::numeric|::pg_catalog\.text|COLLATE pg_catalog\.\S+", " ", sql)
        assert not re.search(r"::(?!numeric|pg_catalog)", sql)          # numeric is a word of the standard, text is not
        assert not re.search(r"[=<>+*/]| - |\bIN \(|DISTINCT FROM|NULLIF|BETWEEN", rest.replace("(*)", "")), rest
        assert set(re.findall(r"(?<!pg_catalog\.)\b([a-z_]+)\(", rest)) == set(), rest
        assert not re.search(r"\b(COUNT|SUM|MIN|MAX|ABS|ROUND|CHAR_LENGTH)\(", rest), rest
