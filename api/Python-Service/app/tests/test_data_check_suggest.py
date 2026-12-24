"""Suggestions come from the live catalog alone: no test here has an indexed source, a revision or a plugin."""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from data_checks import http
from data_checks.model import parse_check
from data_checks.receipts import sign
from data_checks.store import DataCheckStore
from data_checks.suggest import suggest

SECRET, ORIGIN = "s" * 40, "https://dia.example"


def catalog(tables, namespace="app"):
    """A described database. Each table: columns by name, and optionally keys, foreign keys, constraints or facts."""
    schema, facts = [], []
    for name, table in tables.items():
        columns = {"id": "bigint", **table.get("columns", {})}
        space = table.get("namespace", namespace)
        keys = table.get("keys", [["id"]])
        schema.append({"namespace": space, "name": name,
                       "columns": [{"id": f"{space}.{name}.{column}", "name": column, "type": kind} for column, kind in columns.items()],
                       "keys": [{"kind": "unique" if index else "primary", "column_ids": [f"{space}.{name}.{column}" for column in key]}
                                for index, key in enumerate(keys)]})
        facts.append({"namespace": space, "table": name, "base_table": True, "partition": False, "enums": {}, "checks": [],
                      "foreign_keys": [], **table.get("facts", {})})
    return {"version": 1, "tables": schema, "relationships": []}, facts


def key(columns, target, target_columns=("id",), validated=True, namespace="app"):
    return {"name": "fk", "columns": list(columns), "target_namespace": namespace, "target_table": target,
            "target_columns": list(target_columns), "validated": validated}


def found(tables, engine="postgresql"):
    """Suggestions in short: 'orders.customer_id -> customers.id' or 'orders.starts_at <= ends_at'."""
    result = []
    for item in suggest(*catalog(tables), engine):
        check = item["definition"]
        assert parse_check(check).digest() == item["digest"] and item["origin"] == "database"
        columns = ",".join(check["columns"])
        if check["kind"] == "orphan":
            parameters = check["parameters"]
            result.append(f"{check['table']}.{columns} -> {parameters['target_table']}.{','.join(parameters['target_columns'])}")
        else:
            result.append(f"{check['table']}.{columns.replace(',', ' <= ')}")
    return result


def references(column, target, kind="bigint", **target_table):
    return found({"orders": {"columns": {column: kind}}, target: target_table})


# --- references ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("column, target", [
    ("customer_id", "customers"), ("customer_id", "customer"), ("customerId", "Customers"), ("CustomerID", "customers"),
    ("category_id", "categories"), ("address_id", "addresses"), ("status_id", "statuses"), ("status_id", "status"),
    ("box_id", "boxes"), ("person_id", "people"), ("analysis_id", "analyses"), ("movie_id", "movies"),
    ("order_item_id", "order_items"), ("straße_id", "straße")])
def test_a_column_named_after_another_table_is_suggested(column, target):
    assert references(column, target) == [f"orders.{column} -> {target}.id"]


def test_the_name_of_the_key_is_part_of_the_match():
    assert references("customer_uuid", "customers", "uuid", columns={"uuid": "uuid"}, keys=[["id"], ["uuid"]]) == [
        "orders.customer_uuid -> customers.uuid"]
    own_name = {"columns": {"customer_id": "bigint"}, "keys": [["customer_id"]]}
    assert references("customer_id", "customers", **own_name) == ["orders.customer_id -> customers.customer_id"]
    assert references("customer", "customers") == []


def test_a_word_that_every_table_starts_with_is_not_part_of_the_name():
    tables = {"wp_posts": {}, "wp_comments": {"columns": {"post_id": "bigint"}}, "wp_users": {}}
    assert found(tables) == ["wp_comments.post_id -> wp_posts.id"]
    assert found({**tables, "other": {}}) == []


@pytest.mark.parametrize("engine, kind, target_kind, same", [
    ("mysql", "bigint(20) unsigned", "bigint(20)", True), ("mysql", "varchar(36)", "varchar(255)", True),
    ("postgresql", "character varying(36)", "character varying", True), ("postgresql", "text", "bigint", False),
    ("postgresql", "uuid", "bigint", False), ("mysql", "int(11)", "varchar(36)", False)])
def test_the_key_must_have_the_same_type(engine, kind, target_kind, same):
    tables = {"orders": {"columns": {"customer_id": kind}}, "customers": {"columns": {"id": target_kind}}}
    assert bool(found(tables, engine)) is same


def test_a_reference_the_database_enforces_is_not_suggested():
    # The facts hold every foreign key. The normalized schema has no relationship for a deferrable one.
    def orders(**more):
        return {"orders": {"columns": {"customer_id": "bigint"}, "facts": {"foreign_keys": [key(["customer_id"], "customers", **more)]}},
                "customers": {}}
    assert found(orders()) == []
    assert found(orders(namespace="elsewhere")) == []


def test_a_foreign_key_that_was_never_validated_is_suggested_from_structure():
    tables = {"orders": {"columns": {"tenant": "bigint", "buyer": "bigint"},
                         "facts": {"foreign_keys": [key(["tenant", "buyer"], "customers", ["tenant", "id"], validated=False)]}},
              "customers": {"columns": {"tenant": "bigint"}, "keys": [["tenant", "id"]]}}
    [item] = suggest(*catalog(tables), "postgresql")
    assert (item["guessed_from"], item["definition"]["columns"]) == ("structure", ["tenant", "buyer"])
    assert "never validated" in item["reason"]


def test_a_name_that_fits_more_than_one_table_or_none_is_left_alone():
    assert found({"orders": {"columns": {"user_id": "bigint"}}, "user": {}, "users": {}}) == []
    assert found({"comments": {"columns": {"subject_id": "bigint", "subject_type": "text"}}, "subjects": {}}) == []
    assert found({"customers": {"columns": {"customer_id": "bigint"}}}) == []
    assert found({"orders": {"columns": {"parent_id": "bigint", "external_id": "bigint"}}, "customers": {}}) == []


def test_a_table_of_the_same_schema_comes_first():
    schema, facts = catalog({"orders": {"columns": {"customer_id": "bigint"}}, "customers": {}})
    other_schema, other_facts = catalog({"customers": {}}, namespace="archive")
    schema["tables"] += other_schema["tables"]
    [item] = suggest(schema, facts + other_facts, "postgresql")
    assert item["definition"]["parameters"]["target_namespace"] == "app"


def test_a_suggestion_names_a_schema_only_where_databases_have_schemas():
    tables = {"orders": {"columns": {"customer_id": "bigint", "starts_at": "date", "ends_at": "date"}}, "customers": {}}
    named = suggest(*catalog(tables), "postgresql")
    assert [item["definition"]["namespace"] for item in named] == ["app", "app"]
    here, there = (suggest(*catalog(tables, namespace=name), "mysql") for name in ("shop_local", "shop_staging"))
    assert here == there and len(here) == 2
    assert [item["definition"]["namespace"] for item in here] == [None, None]


def test_views_and_partitions_are_left_out():
    column = {"columns": {"customer_id": "bigint"}}
    assert found({"customers": {}, "order_view": {**column, "facts": {"base_table": False}},
                  "orders_2026": {**column, "facts": {"partition": True}}, "orders": column}) == ["orders.customer_id -> customers.id"]


def test_a_table_whose_name_the_renderer_refuses_is_left_out():
    assert found({"orders\\": {"columns": {"customer_id": "bigint"}}, "customers": {}}) == []


# --- periods -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("start, end", [
    ("starts_at", "ends_at"), ("start_date", "end_date"), ("startDate", "endDate"), ("valid_from", "valid_to"),
    ("valid_from", "valid_until"), ("trial_started_at", "trial_ended_at"), ("begin", "end")])
def test_a_start_and_an_end_are_suggested_in_order(start, end):
    moment = "timestamp without time zone"
    assert found({"bookings": {"columns": {end: moment, start: moment}}}) == [f"bookings.{start} <= {end}"]


@pytest.mark.parametrize("columns", [
    {"starts_at": "time", "ends_at": "time"},                         # a night shift
    {"start_date": "date", "end_date": "timestamp"},
    {"start_page": "integer", "end_page": "integer"},
    {"trial_start": "date", "contract_end": "date"},
    {"created_at": "date", "deleted_at": "date"}])
def test_other_pairs_are_not(columns):
    assert found({"bookings": {"columns": columns}}) == []


def test_a_period_the_database_already_checks_is_not_suggested():
    columns = {"starts_at": "date", "ends_at": "date"}
    assert found({"bookings": {"columns": columns, "facts": {"checks": ["CHECK (starts_at <= ends_at)"]}}}) == []
    assert found({"bookings": {"columns": columns, "facts": {"checks": ["CHECK (starts_at > '2000-01-01')"]}}}) != []


# --- the endpoint --------------------------------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    store = DataCheckStore(tmp_path / "data_checks.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app, headers={"X-Internal-Secret": SECRET, "X-User-Id": "alice", "X-Application-Origin": ORIGIN})


def described(**changes):
    schema, facts = catalog({"orders": {"columns": {"customer_id": "bigint"}}, "customers": {}})
    envelope = {"operation": "describe", "sub": "alice", "origin": ORIGIN, "expires_at": int(time.time()) + 100,
                "summary": {"schema": schema, "facts": facts, "warnings": []},
                "provenance": {"project_id": "shop", "engine": "postgresql"}, **changes}
    return {**envelope, "receipt": sign(envelope, SECRET)}


URL = "/data-checks/projects/shop/suggestions"


def test_a_suggestion_is_stored_only_as_a_draft_and_never_offered_twice(client):
    [item] = client.post(URL, json=described()).json()["suggestions"]
    assert client.get("/data-checks/projects/shop/checks").json()["checks"] == []
    body = {"definition": item["definition"], "origin": item["origin"]}
    check = client.post("/data-checks/projects/shop/checks", json=body).json()["check"]
    assert (check["status"], check["digest"]) == ("draft", item["digest"])
    client.put(f"/data-checks/projects/shop/checks/{check['check_id']}/status", json={"status": "dismissed", "version": 1})
    assert client.post(URL, json=described()).json()["suggestions"] == []


def test_only_this_users_signed_catalog_of_this_project_is_read(client):
    changed = {**described(), "sub": "bob"}
    for body in (changed, described(sub="bob"), described(operation="check"), described(expires_at=1),
                 described(provenance={"project_id": "other", "engine": "postgresql"})):
        assert client.post(URL, json=body).status_code == 403


def test_a_suggestion_a_developer_narrowed_is_not_offered_again(client):
    [item] = client.post(URL, json=described()).json()["suggestions"]
    definition = item["definition"]
    narrowed = {**definition, "parameters": {**definition["parameters"], "time_column": "updated_at"},
                "filter": {"op": "is_not_null", "args": [{"op": "column", "name": "id"}]}}
    client.post("/data-checks/projects/shop/checks", json={"definition": narrowed, "origin": "database"})
    assert client.post(URL, json=described()).json()["suggestions"] == []
