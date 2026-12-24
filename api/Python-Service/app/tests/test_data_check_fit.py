"""Types that would make a count wrong or an undo impossible are refused, and the common ones are not."""
import pytest

from data_checks.fit import TypeRefused, needs_zone, refuse_types, refuse_unreliable
from data_checks.model import parse_check
from data_checks.repair import RepairError, parse_repair
from data_checks.sql import dialect_for

ROW, KID = ("app", "t"), ("app", "kid")
col = lambda name: {"op": "column", "name": name}
num = lambda value: {"type": "decimal" if "." in value else "integer", "value": value}
const = lambda kind, value: {"op": "constant", "type": kind, "value": value}
FILLED = {"op": "is_not_null", "args": [col("id")]}
TYPES = {"mysql": {"id": "bigint unsigned", "n": "decimal(10,2)", "f": "float", "d": "double", "s": "varchar(20)", "at": "timestamp", "at2": "timestamp(3)",
                   "plain": "datetime", "day": "date", "e": "enum('a')", "b": "binary(16)", "j": "json", "clock": "time", "bits": "bit(1)"},
         "postgresql": {"id": "bigint", "n": "numeric(10,2)", "f": "real", "d": "double precision", "s": "character varying(20)",
                        "at": "timestamp with time zone", "at2": "timestamp(3) with time zone", "plain": "timestamp without time zone", "day": "date",
                        "e": "other.state", "b": "bytea", "j": "jsonb", "clock": "time with time zone", "bits": "bit(1)", "u": "uuid", "many": "integer[]"}}


def types(engine):
    return {ROW: TYPES[engine], KID: {**TYPES[engine], "pid": TYPES[engine]["id"]}}


def check(kind, columns, parameters=None, filter=None):
    return parse_check({"kind": kind, "namespace": "app", "table": "t", "columns": columns, "parameters": parameters or {}, "filter": filter})


def total(column, expression, **more):
    kid = {"name": "kid", "table": "kid", "columns": ["pid"], "parent_columns": ["id"]}
    return check("aggregate_match", [column], {"children": [kid], "expression": expression, **more})


added = lambda name: {"op": "sum", "child": "kid", "args": [col(name)]}
equal = lambda left, right: {"op": "=", "args": [left, right]}


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.parametrize("trusted,item", [
    (True, check("range", ["f"], {"minimum": num("0")})), (False, check("range", ["f"], {"maximum": num("0.2")})), (True, check("range", ["f"], {"maximum": num("2.0")})),
    (True, check("range", ["d"], {"maximum": num("0.2")})), (True, check("allowed_values", ["d"], {"values": [num("0.1"), num("0.2")]})),
    (False, check("allowed_values", ["f"], {"values": [num("1.0"), num("0.2")]})), (True, check("order", ["d", "d2"])),
    (False, check("order", ["f", "d"])), (False, check("order", ["d", "n"])), (True, check("order", ["n", "id"])),
    (False, total("n", added("d"))), (True, total("n", added("d"), tolerance=num("0.01"))), (False, total("d", added("n"))), (True, total("n", added("n"))),
    (True, total("n", {"op": "count", "child": "kid"})),
    (False, check("required_when", ["s"], {"condition": equal(col("f"), const("decimal", "0.1"))})),
    (False, check("required_when", ["s"], {"condition": equal({"op": "*", "args": [col("d"), col("n")]}, const("integer", "1"))})),
    (True, check("required_when", ["d"], {"condition": FILLED})), (True, check("required_when", ["d"], {"condition": FILLED}, filter=equal(col("s"), const("text", "x")))),
    (False, check("allowed_values", ["n"], {"values": [{"type": "text", "value": "5"}]})), (False, check("allowed_values", ["at"], {"values": [{"type": "text", "value": "5"}]})),
    (True, check("allowed_values", ["e"], {"values": [{"type": "text", "value": "a"}]})),
    (False, check("orphan", ["s"], {"target_table": "kid", "target_columns": ["id"]})), (True, check("orphan", ["s"], {"target_table": "kid", "target_columns": ["s"]})),
    (False, check("allowed_values", ["s"], {"values": [num("1")]})), (False, check("order", ["s", "day"])),
    (False, check("required_when", ["n"], {"condition": equal(col("s"), const("integer", "1"))})), (False, check("required_when", ["n"], {"condition": equal(col("s"), const("boolean", True))})),
    (False, total("n", added("s"))), (True, total("n", {"op": "count", "child": "kid", "args": [col("s")]})),
    (True, check("required_when", ["n"], {"condition": equal({"op": "coalesce", "args": [col("s"), const("text", "")]}, const("text", ""))})),
])
def test_a_check_is_refused_only_where_the_database_would_compare_wrongly(engine, trusted, item):
    known = types(engine)
    known[ROW] = {**known[ROW], "d2": known[ROW]["d"]}
    if trusted:
        refuse_unreliable(item, known, dialect_for(engine))
    else:
        with pytest.raises(TypeRefused):
            refuse_unreliable(item, known, dialect_for(engine))


def repair_of(engine, column, rule="set_null", key="id", domains=(), enums=("e",), item=None, **more):
    item = item or check("required_when", [column], {"condition": FILLED}) if rule != "set_null" else check(
        "orphan", [column], {"target_table": "kid", "target_columns": ["id"]})
    rule = parse_repair({"rule": rule, "column": column, **more}, item)
    refuse_types(item, rule, types(engine), dialect_for(engine), domains=list(domains), enums=list(enums) if engine == "postgresql" else [], primary_key=[key])


def test_an_enum_is_not_compared_with_a_number():
    """MySQL takes the number for the position of the value: 1 is the first one, which here is '0'."""
    known = types("mysql")
    known[ROW] = {**known[ROW], "e": "enum('0','1')"}
    for value, trusted in ((const("integer", "1"), False), (const("text", "1"), True)):
        item = check("required_when", ["s"], {"condition": equal(col("e"), value)})
        if trusted:
            refuse_unreliable(item, known, dialect_for("mysql"))
        else:
            with pytest.raises(TypeRefused, match="e holds text"):
                refuse_unreliable(item, known, dialect_for("mysql"))


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_a_repair_is_offered_for_the_common_types(engine):
    for column in ("n", "s", "at", "plain", "day", "e", *(["b"] if engine == "mysql" else ["u"])):
        repair_of(engine, column)
    for column in ("f", "d", "j", "clock", "bits", *(["b", "many"] if engine == "postgresql" else [])):
        with pytest.raises(RepairError):
            repair_of(engine, column)
    with pytest.raises(RepairError, match="d holds approximate"):
        repair_of(engine, "n", key="d")
    with pytest.raises(RepairError, match="do not support the type of n"):
        repair_of(engine, "n", domains=["n"])
    value = {"value": {"type": "text", "value": "x"}}
    if engine == "mysql":
        with pytest.raises(RepairError, match="type of b"):
            repair_of(engine, "b", "set_value", **value)
    item = total("n", added("d"), tolerance=num("0.01"))
    with pytest.raises(RepairError, match="d holds approximate"):
        refuse_types(item, parse_repair({"rule": "recalculate", "column": "n"}, item), types(engine), dialect_for(engine), domains=[], enums=[], primary_key=["id"])


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_a_value_is_copied_only_between_columns_of_one_kind(engine):
    for column, source in (("n", "id"), ("plain", "day"), ("at", "at2"), ("s", "s2")):
        known = types(engine)
        known[ROW] = {**known[ROW], "s2": "text"}
        item = check("required_when", [column], {"condition": FILLED})
        refuse_types(item, parse_repair({"rule": "set_column", "column": column, "source": source}, item), known, dialect_for(engine), domains=[], enums=[], primary_key=["id"])
    for column, source in (("at", "plain"), ("plain", "at"), ("s", "at"), ("at", "s"), ("s", "n"), ("s", "e"), ("n", "d"), ("day", "clock")):
        with pytest.raises(RepairError, match="another type"):
            repair_of(engine, column, "set_column", source=source)


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_the_time_zone_matters_only_where_a_point_in_time_meets_something_else(engine):
    dialect, moment = dialect_for(engine), {"type": "datetime", "value": "2026-01-01 00:00:00"}
    def needs(item, **rule):
        return needs_zone(item, parse_repair(rule, item), types(engine), dialect)
    orphan = check("orphan", ["n"], {"target_table": "kid", "target_columns": ["id"], "soft_delete_column": "at", "time_column": "at2"})
    assert not needs(orphan, rule="set_null", column="n")
    empty = lambda name, **more: check("required_when", [name], {"condition": FILLED}, **more)
    assert not needs(empty("at", filter={"op": "is_null", "args": [col("at2")]}), rule="set_column", column="at", source="at2")
    assert not needs(empty("plain"), rule="set_value", column="plain", value=moment)
    assert needs(empty("at"), rule="set_value", column="at", value=moment)
    assert needs(empty("n", filter={"op": "<", "args": [col("at"), const("date", "2026-01-01")]}), rule="set_value", column="n", value=num("1"))
    order = check("order", ["at", "plain"])
    assert needs(order, rule="set_column", column="plain", source="day")
    assert not needs(check("order", ["at", "at2"]), rule="set_column", column="at2", source="at")
    # A calculation with a child's point in time counts too.
    last = lambda *extra: total("at", {"op": "coalesce", "args": [{"op": "max", "child": "kid", "args": [col("at2")]}, *extra]} if extra else {"op": "max", "child": "kid", "args": [col("at2")]})
    assert not needs(last(), rule="recalculate", column="at")
    assert needs(last(col("day")), rule="recalculate", column="at")
