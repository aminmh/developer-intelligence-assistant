"""A repair rule fits its check, its values are never guessed, and its preview changes nothing it would not make right."""
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from data_checks import http
from data_checks.model import KINDS, parse_check
from data_checks.repair import RULES, RepairError, parse_repair, refuse_unsafe
from data_checks.sql import DIALECTS, RenderError, render_preview
from data_checks.store import DataCheckStore
from tests.test_data_check_sql import EXAMPLES, text

ENGINES = sorted(DIALECTS)
SECRET = "s" * 40
number = lambda value: {"type": "integer", "value": str(value)}
REPAIRS = {
    "orphan": [{"rule": "set_null", "column": "customer_id"}, {"rule": "set_value", "column": "customer_id", "value": number(7)}],
    "allowed_values": [{"rule": "map_values", "column": "status", "mapping": [{"from": text("Paid"), "to": text("paid")}]}],
    "required_when": [{"rule": "set_column", "column": "paid_at", "source": "updated_at"},
                      {"rule": "set_value", "column": "paid_at", "value": {"type": "date", "value": "2026-01-01"}}],
}


def check_of(kind, **changes):
    columns, parameters = EXAMPLES[kind]
    return parse_check({"kind": kind, "namespace": "shop", "table": "orders", "columns": columns, "parameters": parameters, **changes})


def repairs_of(kind):
    column = EXAMPLES[kind][0][0]
    return REPAIRS.get(kind) or [{"set_column": {"rule": "set_column", "column": column, "source": "other"},
                                  "set_value": {"rule": "set_value", "column": column, "value": number(1)},
                                  "recalculate": {"rule": "recalculate", "column": column}}[rule] for rule in RULES[kind]]


# --- rules ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_rules_are_those_of_the_kind_and_no_other(kind):
    every = {rule for rules in RULES.values() for rule in rules}
    assert [repair["rule"] for repair in repairs_of(kind)] == list(RULES[kind])
    for repair in repairs_of(kind):
        assert parse_repair(repair, check_of(kind)).definition == repair
    for rule in every - set(RULES[kind]):
        with pytest.raises(RepairError):
            parse_repair({"rule": rule, "column": EXAMPLES[kind][0][0]}, check_of(kind))


def test_rules_give_no_value_where_nobody_can_know_it():
    with pytest.raises(RepairError, match="backup"):
        parse_repair({"rule": "set_null", "column": "number"}, check_of("duplicate"))


BAD = [
    ("orphan", {"rule": "set_null", "column": "status"}, "must be one of: customer_id"),
    ("orphan", {"rule": "set_null", "column": "customer_id", "sql": "x"}, "unknown fields"),
    ("orphan", {"rule": "set_value", "column": "customer_id"}, "needs: value"),
    ("orphan", {"rule": "set_value", "column": "customer_id", "value": "1; DROP TABLE x"}, "must be an object"),
    ("orphan", {"rule": ["set_null"], "column": "customer_id"}, "must be one of"),
    ("orphan", "set_null", "must be one of"),
    ("required_when", {"rule": "set_column", "column": "paid_at", "source": "paid_at"}, "another column"),
    ("allowed_values", {"rule": "map_values", "column": "status", "mapping": []}, "list of"),
    ("allowed_values", {"rule": "map_values", "column": "status", "mapping": [{"from": text("a"), "to": text("b")}]}, "the check allows"),
    ("allowed_values", {"rule": "map_values", "column": "status", "mapping": [{"from": text("open"), "to": text("paid")}]}, "a value that the check allows"),
    ("allowed_values", {"rule": "map_values", "column": "status", "mapping": [{"from": number(1), "to": text("paid")}]}, "one type"),
    ("allowed_values", {"rule": "map_values", "column": "status", "mapping": [{"from": text("a"), "to": text("paid")}] * 2}, "twice"),
]


@pytest.mark.parametrize("kind,repair,message", BAD)
def test_rules_refuse_what_does_not_fit(kind, repair, message):
    with pytest.raises(RepairError, match=message):
        parse_repair(repair, check_of(kind))


def test_rules_refuse_a_calculation_over_the_table_itself():
    child = {"name": "items", "table": "orders", "columns": ["parent_id"], "parent_columns": ["id"]}
    for namespace in ("shop", None):
        check = check_of("aggregate_match", namespace=namespace, parameters={"children": [child], "expression": {"op": "count", "child": "items"}})
        with pytest.raises(RepairError, match="reads the table"):
            parse_repair({"rule": "recalculate", "column": check.columns[0]}, check)


def test_rules_for_a_reference_over_several_columns_only_clear_it():
    check = check_of("orphan", columns=["tenant", "customer_id"], parameters={"target_table": "customers", "target_columns": ["tenant", "id"]})
    assert parse_repair({"rule": "set_null", "column": "customer_id"}, check).column == "customer_id"
    with pytest.raises(RepairError, match="only be set to null"):
        parse_repair({"rule": "set_value", "column": "customer_id", "value": number(1)}, check)


@pytest.mark.parametrize("change,message", [
    ({"primary_key": []}, "no primary key"), ({"primary_key": ["id", "customer_id"]}, "part of the primary key"),
    ({"generated": ["customer_id"]}, "calculates customer_id itself"), ({"nullable": []}, "cannot be empty")])
def test_rules_need_a_row_that_can_be_named_and_a_column_that_can_be_set(change, message):
    table = {"primary_key": ["id"], "generated": [], "nullable": ["customer_id"]}
    empty = parse_repair(REPAIRS["orphan"][0], check_of("orphan"))
    refuse_unsafe(empty, table)
    with pytest.raises(RepairError, match=message):
        refuse_unsafe(empty, {**table, **change})
    refuse_unsafe(parse_repair(REPAIRS["orphan"][1], check_of("orphan")), {**table, "nullable": []})


def test_rules_and_check_share_one_digest():
    check, other = check_of("orphan"), check_of("orphan", filter={"op": "is_null", "args": [{"op": "column", "name": "x"}]})
    empty, seven = (parse_repair(repair, check) for repair in REPAIRS["orphan"])
    assert len({empty.digest(check), seven.digest(check), empty.digest(other), check.digest()}) == 4


# --- preview -------------------------------------------------------------------------------------------------------

def types_for(engine, kind):
    check = check_of(kind)
    names = {*check.target_columns(), "id", "other", "updated_at"}
    return {name: "integer" if engine == "postgresql" else "int" for name in names}


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("kind", [kind for kind in KINDS if RULES[kind]])
def test_preview_only_reads(kind, engine):
    check = check_of(kind)
    for definition in repairs_of(kind):
        statements = render_preview(check, parse_repair(definition, check), engine, ["id"], types_for(engine, kind))
        assert len(statements) == 2 and all(statement.startswith("SELECT ") and ";" not in statement for statement in statements)
        assert not re.search(r"\b(UPDATE|INSERT|DELETE|INTO)\b", " ".join(statements))
        assert statements[1].endswith("LIMIT 20")


def test_preview_does_not_trust_a_rule_that_was_built_by_hand():
    from data_checks.repair import Repair

    with pytest.raises(RepairError):
        render_preview(check_of("orphan"), Repair({"rule": "set_value", "column": "customer_id", "value": "1 OR 1=1"}), "mysql", ["id"],
                       types_for("mysql", "orphan"))
    check = check_of("orphan")
    with pytest.raises(RenderError):
        render_preview(check, parse_repair(REPAIRS["orphan"][0], check), "postgresql", ["id"],
                       {**types_for("postgresql", "orphan"), "customer_id": '"a\\! touch x"'})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    store = DataCheckStore(tmp_path / "data_checks.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app, headers={"X-Internal-Secret": SECRET, "X-User-Id": "alice"})


def test_preview_is_bound_to_the_confirmed_version_and_the_rule(client):
    base = "/data-checks/projects/shop/checks"
    check = client.post(base, json={"definition": check_of("orphan").definition, "origin": "manual"}).json()["check"]
    path, body = f"{base}/{check['check_id']}", {"repair": REPAIRS["orphan"][0], "version": 1}
    assert client.get(path).json()["repair_rules"] == ["set_null", "set_value"]
    assert client.post(f"{path}/repair", json=body).status_code == 409
    client.put(f"{path}/status", json={"status": "confirmed", "version": 1})
    answer = client.post(f"{path}/repair", json=body).json()
    assert answer["digest"] == parse_repair(body["repair"], check_of("orphan")).digest(check_of("orphan"))
    assert client.post(f"{path}/repair", json={**body, "version": 2}).status_code == 409
    assert client.post(f"{path}/repair", json={**body, "repair": {"rule": "recalculate", "column": "customer_id"}}).status_code == 422
    assert client.post(f"{path}/repair".replace("/shop/", "/other/"), json=body).status_code == 404
