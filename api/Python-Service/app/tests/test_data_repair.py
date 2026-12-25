"""A repair rule fits its check, its values are never guessed, and its preview changes nothing it would not make right."""
import base64
import io
import re
import time
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from data_checks import http
from data_checks.model import KINDS, parse_check
from data_checks.repair import RULES, RepairError, parse_repair, refuse_unsafe
from data_checks.sql import DIALECTS, RenderError, render_preview
from data_checks.store import DataCheckStore
from tests.test_data_check_sql import EXAMPLES, plain, text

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
    ({"generated": ["customer_id"]}, "calculates customer_id itself"), ({"nullable": []}, "cannot be empty"),
    ({"on_update": ["id"]}, "undo could not find"),
    ({"calculated": ["id"]}, "calculates id from other columns"), ({"inherited": True}, "inherit from this one"), ({"partition": True}, "part of a partitioned"),
    ({"transactional": False}, "without transactions"), ({"references": [{"column": "customer_id", "table": "invoices"}]}, "invoices refers to"),
    ({"references": [{"column": "sum", "table": "invoices"}]}, "invoices refers to")])
def test_rules_need_a_row_that_can_be_named_and_a_column_that_can_be_set(change, message):
    table = {"primary_key": ["id"], "generated": [], "nullable": ["customer_id"], "on_update": ["updated_at"], "calculated": ["sum"],
             "references": [{"column": "number", "table": "invoices"}], "inherited": False, "partition": False, "transactional": True}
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


# --- package -------------------------------------------------------------------------------------------------------

def package_of(kind, engine, limit=1, repair=None):
    from data_checks.package import render_package

    check = check_of(kind)
    types = types_for(engine, kind)
    repair = parse_repair(repair or repairs_of(kind)[0], check)
    fact = lambda name: {"name": name, "type": types[name], "collation": None}
    return render_package(check, repair, engine, [fact("id")], fact(repair.column), limit, "dia_repair_1")


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("kind", [kind for kind in KINDS if RULES[kind]])
def test_package_is_a_list_of_single_statements_in_order(kind, engine):
    statements = package_of(kind, engine, 2001)
    assert list(dict.fromkeys(item.role for item in statements)) == ["detect", "create", "fill", "update", "verify", "undo", "drop"]
    assert all(";" not in item.sql and not re.search(r"(?<!@)@(?!@)", item.sql) for item in statements)
    updates = [plain(item.sql) for item in statements if item.role == "update"]
    assert len(updates) == 3 and all("applied_at = CURRENT_TIMESTAMP" in sql and "<= 2001" in sql for sql in updates)
    assert "n.seq >= 1001 AND n.seq < 2001" in updates[1] and "n.seq >= 2001 AND n.applied_at" in updates[2]
    assert any("READ COMMITTED" in item.sql for item in statements) == (engine != "postgresql")


def test_package_refuses_too_many_rows_and_a_type_that_is_not_one():
    from data_checks.package import MAX_ROWS, render_package

    for limit in (0, MAX_ROWS + 1):
        with pytest.raises(RenderError, match="filter"):
            package_of("range", "mysql", limit)
    assert sum(item.role == "update" for item in package_of("range", "mysql", MAX_ROWS)) == 100
    check = check_of("orphan")
    for kind in ("int); DROP TABLE x", "int\n", "a\\b"):
        with pytest.raises(RenderError):
            render_package(check, parse_repair(REPAIRS["orphan"][0], check), "mysql", [{"name": "id", "type": kind}],
                           {"name": "customer_id", "type": "int"}, 1, "dia_repair_1")
    with pytest.raises(RenderError, match="float"):
        render_package(check_of("range"), parse_repair(repairs_of("range")[1], check_of("range")), "mysql", [{"name": "id", "type": "int"}],
                       {"name": check_of("range").columns[0], "type": "float"}, 1, "dia_repair_1")


ORIGIN = "https://app.example"


@pytest.fixture
def confirmed(client):
    """A confirmed check, its path, and a function that makes the preview a helper would sign."""
    from data_checks.receipts import sign

    base = "/data-checks/projects/shop/checks"
    check = client.post(base, json={"definition": check_of("orphan").definition, "origin": "manual"}).json()["check"]
    path = f"{base}/{check['check_id']}"
    client.put(f"{path}/status", json={"status": "confirmed", "version": 1})

    def preview(repair=REPAIRS["orphan"][0], secret=SECRET, summary=None, provenance=None, **changes):
        digest = parse_repair(repair, check_of("orphan")).digest(check_of("orphan"))
        fact = lambda name: {"name": name, "type": "bigint", "collation": None}
        envelope = {"operation": "preview", "sub": "alice", "origin": ORIGIN, "expires_at": int(time.time()) + 1700,
                    "summary": {"kind": "preview", "rows_checked": 9, "bad_rows": 3, "rows_to_change": 2, "on_update": [], "references_known": True, "key": [fact("id")], "column": fact("customer_id"), **(summary or {})},
                    "provenance": {"project_id": "shop", "repair_sha256": digest, "environment": "staging", "host_id": "h", "container_id": "b" * 64,
                                   "image_id": "i", "engine": "mysql", "engine_version": "8", "database": "app",
                                   "ran_at": "2026-12-24T10:00:00+00:00", **(provenance or {})}, **changes}
        return {**envelope, "receipt": sign(envelope, secret)}

    def ask(preview, headers=None, **changes):
        body = {"repair": REPAIRS["orphan"][0], "version": 1, "preview": preview, "row_limit": 50, "cause": "unknown", **changes}
        return client.post(f"{path}/package", json=body, headers={"X-Application-Origin": ORIGIN, **(headers or {})})

    return client, path, preview, ask


def test_package_is_given_for_a_signed_preview_and_recorded(confirmed):
    client, path, preview, ask = confirmed
    signed = preview()
    answer = ask(signed, cause="fixed", cause_revision="v1.9.1").json()
    assert [item["name"] for item in answer["files"]] == ["00_README.md", "01_detect.sql", "02_create.sql", "03_fill.sql", "04_update.sql",
                                                         "05_verify.sql", "06_undo.sql", "99_drop.sql"]
    guide, table = answer["files"][0]["content"], answer["repair"]["repair_table"]
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(answer["archive"]["base64"]))) as archive:
        assert {name: archive.read(name).decode() for name in archive.namelist()} == {item["name"]: item["content"] for item in answer["files"]}
    assert answer["archive"]["name"] == f"{table}.zip"
    assert "found 3 bad rows, and this repair would change 2" in guide
    assert "`v1.9.1`" in guide and table in guide and "not fixed" not in guide and "skips application code" in guide
    assert all(table in item["content"] for item in answer["files"][2:])
    [saved] = client.get(path).json()["repairs"]
    assert (saved["downloaded_by"], saved["cause"], saved["row_limit"], saved["rows_to_change"]) == ("alice", "fixed", 50, 2)
    assert ask(signed).json()["repair"]["repair_table"] == table and ask(preview(expires_at=int(time.time()) + 900)).json()["repair"]["repair_table"] != table
    for cause, words in (("not_fixed", "The cause is not fixed"), ("unknown", "not known whether")):
        assert words in ask(signed, cause=cause).json()["files"][0]["content"]
    client.delete(path)
    assert client.get(path).status_code == 404


def test_package_says_which_time_zone_it_was_made_in(confirmed):
    _, _, preview, ask = confirmed
    files = {item["name"]: item["content"] for item in ask(preview(summary={"time_zone": "Asia/Tehran"})).json()["files"]}
    assert "SET time_zone = 'Asia/Tehran'" in files["00_README.md"]
    assert all("SET time_zone = 'Asia/Tehran'" in files[name] for name in ("01_detect.sql", "03_fill.sql", "04_update.sql", "05_verify.sql"))
    assert "SET time_zone = 'Asia/Tehran'" in files["06_undo.sql"]          # MySQL copies a timestamp through the zone
    other = {item["name"]: item["content"] for item in ask(preview(summary={"time_zone": "Asia/Tehran"}, provenance={"engine": "postgresql"})).json().get("files", [])}
    assert "zone" not in other.get("06_undo.sql", "").lower()
    assert "time_zone" not in "".join(item["content"] for item in ask(preview()).json()["files"])
    assert ask(preview(summary={"time_zone": "x'; DROP TABLE y"})).status_code == 422


def test_package_keeps_automatic_timestamps_and_says_what_was_not_seen(confirmed):
    _, _, preview, ask = confirmed
    files = {item["name"]: item["content"] for item in ask(preview(summary={"on_update": ["updated_at"], "references_known": False})).json()["files"]}
    for name in ("04_update.sql", "06_undo.sql"):
        assert "t.`updated_at` = t.`updated_at`, " in files[name]
    guide = files["00_README.md"]
    assert "keep `updated_at` as it is" in guide and "could not see whether tables of other databases" in guide
    assert "Statements before it" in guide and "changes nothing.\"" not in guide
    plain = ask(preview()).json()["files"][0]["content"]
    assert "as it is, so" not in plain and "could not see" not in plain and "storage engine" in plain
    assert ask(preview(summary={"on_update": "updated_at"})).status_code == 422


def test_package_files_hold_no_transaction_of_their_own(confirmed):
    """One would end the transaction that a developer has open, and cancel or fix the repair."""
    _, _, preview, ask = confirmed
    for engine in ENGINES:
        for item in ask(preview(provenance={"engine": engine})).json()["files"][1:]:
            assert not re.search(r"(?im)^\s*(BEGIN|START|COMMIT|ROLLBACK)\b", item["content"]), (engine, item["name"])


def test_package_needs_a_preview_of_this_user_check_and_rule(confirmed):
    client, path, preview, ask = confirmed
    signed = preview()
    for bad in (preview(secret="x" * 40), preview(sub="bob"), preview(origin="https://evil.example"), preview(operation="check"),
                preview(expires_at=1), preview(provenance={"project_id": "other"}), {**signed, "summary": {**signed["summary"], "rows_to_change": 1}}):
        assert ask(bad).status_code == 403
    assert ask(signed, headers={"X-User-Id": "bob"}).status_code == 403
    assert ask(signed, repair=REPAIRS["orphan"][1]).status_code == 409             # another rule than the preview's
    assert ask(preview(summary={"samples": ["x"]})).status_code == 422
    assert ask(preview(provenance={"engine": "oracle"})).status_code == 422
    for change in ({"row_limit": 100_001}, {"row_limit": 0}, {"cause": "fixed"}, {"cause": "unknown", "cause_revision": "v1"},
                   {"cause": "fixed", "cause_revision": "v1`\n# x"}, {"cause": "maybe"}, {"rows": []}):
        assert ask(signed, **change).status_code == 422, change
    changed = {**check_of("orphan").definition, "filter": {"op": "is_null", "args": [{"op": "column", "name": "x"}]}}
    client.put(path, json={"definition": changed, "version": 1})
    assert ask(signed).status_code == 409                                          # not the version of the preview
    client.put(f"{path}/status", json={"status": "confirmed", "version": 2})
    assert ask(signed, version=2).status_code == 409                               # confirmed again, but another check
    assert client.get(path).json()["repairs"] == []


def test_package_preview_lasts_long_enough_to_fill_in_the_form():
    from data_checks.receipts import LIFETIME, lifetime

    assert lifetime("preview") == 1800 and lifetime("check") == lifetime("describe") == LIFETIME == 120
