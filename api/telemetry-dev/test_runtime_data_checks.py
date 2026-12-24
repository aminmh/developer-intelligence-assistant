from __future__ import annotations

import base64
import atexit
import hashlib
import hmac
import io
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime_data_checks as checks
import runtime_schema as runtime
import runtime_schema_catalog as catalog
import runtime_setup as setup
import runtime_ssh_credentials as credentials

atexit.unregister(credentials.stop_agent)

ORIGIN = "http://localhost:3000"
SECRET = b"s" * 40
SOURCE = {"project_id": "shop", "environment": "staging", "host_id": "a" * 64, "container_id": "b" * 64,
          "image_id": "sha256:" + "c" * 64, "service": "database", "state": "running"}
CHECK = {"kind": "range", "namespace": "app", "table": "orders", "columns": ["discount"],
         "parameters": {"minimum": {"type": "integer", "value": "0"}, "time_column": "updated_at"}}
LIVE = [{"kind": "table", "namespace": "app", "table": "orders", "base": 1},
        *({"kind": "column", "namespace": "app", "table": "orders", "name": name, "type": kind}
          for name, kind in (("id", "bigint(20)"), ("discount", "decimal(20,2)"), ("updated_at", "datetime(6)"))),
        {"kind": "key", "namespace": "app", "table": "orders", "name": "id"}]
DISCOVERY = [[{"kind": "version", "value": "8.0.40"}, {"kind": "database", "value": "app"}]]
RESULT = [{"kind": "summary", "rows_checked": 9, "bad_rows": 1, "earliest": "2026-12-01 10:00:00.000000",
           "latest": "2026-12-01 10:00:00.000000"},
          {"kind": "sample", "key": {"id": "12345678901234567"}, "values": {"discount": "-1.00"}}]


REAL_QUERY = catalog.Client.query          # the tests replace it on the class


def digest(check=CHECK):
    return checks.model.parse_check(check).digest()


def token(operation="check", **changes):
    claims = {"aud": "runtime-helper", "origin": ORIGIN, "sub": "alice", "exp": int(time.time()) + 120,
              "jti": os.urandom(8).hex(), "operation": "runtime-data-check-" + operation,
              **{key: SOURCE[key] for key in ("project_id", "environment", "host_id", "container_id", "image_id")},
              "database": "app", "schemas": [], **({"check_sha256": digest()} if operation == "check" else {}), **changes}
    encode = lambda value: base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    signed = encode({"alg": "HS256", "typ": "JWT"}) + "." + encode(claims)
    key = hmac.new(SECRET, b"devassistant-runtime-helper-v1", hashlib.sha256).digest()
    return signed + "." + base64.urlsafe_b64encode(hmac.new(key, signed.encode(), hashlib.sha256).digest()).decode().rstrip("=")


class DataCheckTests(unittest.TestCase):
    def setUp(self):
        self.body = {"source": dict(SOURCE), "database": "app", "check": CHECK}
        self.answers = [*DISCOVERY, LIVE, RESULT]
        self.sent = []
        self.inspected = Mock(return_value={"Image": "mysql:8"})

        def query(client, sql, database=None, **_):
            self.sent.append(sql)
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        for target, name, value in ((setup, "shared_secret", lambda: SECRET), (runtime, "connect", Mock()),
                                    (runtime, "inspect_source", self.inspected), (catalog.Client, "query", query)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_check(self, encoded=None, operation="check", origin=ORIGIN):
        return checks.handle(operation, self.body, encoded or token(operation), origin, setup)

    def refused(self, status, *args, **kwargs):
        with self.assertRaises(runtime.SchemaError) as raised:
            self.run_check(*args, **kwargs)
        self.assertEqual(raised.exception.status, status)
        return str(raised.exception)

    # authorization

    def test_a_token_works_once(self):
        encoded = token()
        self.assertEqual(self.run_check(encoded)["status"], "ok")
        self.answers = [*DISCOVERY, LIVE, RESULT]
        self.assertIn("already used", self.refused(403, encoded))
        self.assertEqual(len(self.answers), 3)

    def test_used_ids_are_forgotten_only_after_their_token_expired(self):
        now = time.time()
        with patch.object(checks, "_used", {"old": now - 1, "current": now + 60}):
            checks.use_once({"jti": "new", "exp": now + 100})
            self.assertEqual(set(checks._used), {"current", "new"})

    def test_a_token_for_something_else_is_refused_before_the_database_is_reached(self):
        for changes in ({"operation": "runtime-schema-extract"}, {"operation": "runtime-data-check-describe"},
                        {"exp": time.time() - 1}, {"exp": time.time() + 9000}, {"sub": ""}, {"jti": None},
                        {"database": "other"}, {"schemas": ["app"]}, {"container_id": "d" * 64}, {"project_id": "other"},
                        {"image_id": "other"}, {"check_sha256": None}, {"check_sha256": "0" * 64}):
            with self.subTest(changes=changes):
                self.refused(403, token(**changes))
        self.refused(403, origin="https://evil.test")
        self.assertEqual(self.sent, [])

    def test_a_check_changed_after_authorization_is_refused(self):
        self.body["check"] = {**CHECK, "columns": ["password"]}
        self.refused(403)
        self.body["check"] = {**CHECK, "sql": "SELECT 1"}
        self.refused(400)
        self.body["check"] = "SELECT 1"
        self.refused(400)
        self.assertEqual(self.sent, [])

    def test_sql_has_no_way_in(self):
        self.body["sql"] = "SELECT 1"
        self.refused(400)
        with self.assertRaises(runtime.SchemaError):
            checks.handle("query", {"source": SOURCE}, token("query"), ORIGIN, setup)

    # running

    def test_a_run_returns_a_signed_summary_and_unsigned_samples(self):
        answer = self.run_check()
        envelope = answer["result"]
        self.assertEqual(answer["samples"], [{"key": {"id": "12345678901234567"}, "values": {"discount": "-1.00"}}])
        self.assertNotIn("12345678901234567", json.dumps(envelope))
        self.assertEqual((envelope["summary"]["rows_checked"], envelope["summary"]["bad_rows"]), (9, 1))
        self.assertEqual(envelope["provenance"]["check_sha256"], digest())
        self.assertEqual((envelope["provenance"]["engine"], envelope["provenance"]["database"]), ("mysql", "app"))
        with patch.dict(os.environ, {"RAG_CALLBACK_SECRET": SECRET.decode()}):
            checks.receipts.verify(envelope, operation="check", user="alice", origin=ORIGIN)
            with self.assertRaises(checks.receipts.InvalidReceipt):
                checks.receipts.verify({**envelope, "summary": {**envelope["summary"], "bad_rows": 0}},
                                       operation="check", user="alice", origin=ORIGIN)
        self.assertEqual(self.inspected.call_count, 2)

    def test_the_statements_come_from_the_renderer_with_server_side_limits(self):
        self.run_check()
        statements = self.sent[-1].split(";\n")
        self.assertEqual(statements[0], "SET SESSION max_execution_time = 10000")
        self.assertTrue(statements[-2].startswith("SELECT JSON_OBJECT('kind', 'summary'"))
        self.assertTrue(statements[-1].endswith("LIMIT 20;"))

    def test_a_missing_table_or_column_is_named_and_nothing_runs(self):
        view = [{**LIVE[0], "base": 0}, *LIVE[1:]]
        without_column = [row for row in LIVE if row.get("name") != "discount"]
        for live, missing in (([], {"namespace": "app", "table": "orders"}), (view, {"namespace": "app", "table": "orders"}),
                              (without_column, {"namespace": "app", "table": "orders", "column": "discount"})):
            with self.subTest(missing=missing):
                self.answers, self.sent[:] = [*DISCOVERY, live], []
                answer = self.run_check()
                self.assertEqual((answer["status"], answer["missing"]), ("schema_mismatch", [missing]))
                self.assertNotIn("result", answer)
                self.assertEqual(len(self.sent), 2)

    def test_system_tables_and_other_databases_are_out_of_reach(self):
        for namespace in ("mysql", "information_schema", "other"):
            check = {**CHECK, "namespace": namespace}
            self.body["check"], self.answers = check, list(DISCOVERY)
            answer = self.run_check(token(check_sha256=digest(check)))
            self.assertEqual((answer["status"], answer["missing"]), ("schema_mismatch", [{"namespace": namespace}]))

    def test_a_check_that_leaves_the_database_open_runs_in_the_one_the_token_names(self):
        check = {**CHECK, "namespace": None}
        self.body["check"] = check
        envelope = self.run_check(token(check_sha256=digest(check)))["result"]
        self.assertIn("`app`.`orders`", self.sent[-1])
        self.assertEqual((envelope["provenance"]["check_sha256"], envelope["provenance"]["database"]), (digest(check), "app"))
        self.answers = [*DISCOVERY, LIVE, RESULT]
        self.refused(403, token(check_sha256=digest()))         # the same check, but with the database written into it
        self.refused(403, token(check_sha256=digest(check), database="other"))

    def test_the_time_column_must_hold_a_time(self):
        self.answers = [*DISCOVERY, [{**row, "type": "varchar(255)"} if row.get("name") == "updated_at" else row for row in LIVE]]
        self.assertIn("date or time", self.refused(422))

    def test_a_time_the_database_cannot_express_as_a_date_is_left_out(self):
        self.answers[-1] = [{**RESULT[0], "earliest": "-infinity", "latest": None}]
        self.assertEqual(set(self.run_check()["result"]["summary"]), {"kind", "rows_checked", "bad_rows"})

    def test_a_stopped_statement_gives_no_count(self):
        for diagnostics in ("ERROR 3024 (HY000) at line 5", "ERROR 1205 (HY000) at line 5"):
            self.answers = [*DISCOVERY, LIVE, runtime.CommandFailed("failed", diagnostics)]
            answer = self.run_check()
            self.assertEqual(answer["status"], "timed_out")
            self.assertNotIn("result", answer)
        self.answers = [*DISCOVERY, runtime.SchemaError("slow", 408)]
        self.assertEqual(self.run_check()["status"], "timed_out")

    def test_a_database_error_never_shows_what_the_database_said(self):
        failure = runtime.CommandFailed(checks._MESSAGES["failed"], "invalid input syntax: alice@example.com")
        self.answers = [*DISCOVERY, LIVE, failure]
        self.assertNotIn("alice", self.refused(422))

    def test_a_container_that_changed_during_the_run_discards_the_result(self):
        self.inspected.side_effect = [{"Image": "mysql:8"}, runtime.SchemaError("changed", 409)]
        self.refused(409)

    def test_a_check_has_its_own_time_and_output_limits(self):
        budget = runtime.Budget(timeout=30, max_bytes=64, messages=checks._MESSAGES)
        with self.assertRaises(runtime.SchemaError) as raised:
            budget.run([sys.executable, "-c", "print('x' * 1000)"])
        self.assertEqual((raised.exception.status, str(raised.exception)), (413, checks._MESSAGES["large"]))
        with self.assertRaises(runtime.CommandFailed) as raised:
            runtime.Budget(messages=checks._MESSAGES).run([sys.executable, "-c", "import sys; sys.exit('secret')"])
        self.assertNotIn("secret", str(raised.exception))
        self.assertIn("secret", raised.exception.diagnostics)

    def test_a_value_with_an_unusual_line_break_does_not_split_a_row(self):
        row = {"kind": "sample", "key": {"id": "1"}, "values": {"note": "a\u2028b\u2029c\u0085d\x0be\nf"}}
        docker = Mock()
        docker.run.return_value = json.dumps({"kind": "summary"}) + "\r\n" + json.dumps(row, ensure_ascii=False) + "\n"
        self.assertEqual(REAL_QUERY(catalog.Client(docker, SOURCE["container_id"], "mysql"), "SELECT 1;"), [{"kind": "summary"}, row])

    def test_postgresql_answers_in_utf8_whatever_the_database_uses(self):
        docker = Mock()
        docker.run.return_value = ""
        REAL_QUERY(catalog.Client(docker, SOURCE["container_id"], "postgresql"), "SELECT 1;", "app")
        self.assertIn("PGCLIENTENCODING=UTF8", " ".join(docker.run.call_args.args[0]))

    # preview

    def preview(self, **claims):
        repair = {"rule": "set_value", "column": "discount", "value": {"type": "integer", "value": "0"}}
        check = checks.model.parse_check(CHECK)
        self.body = {"source": dict(SOURCE), "database": "app", "check": CHECK, "repair": repair, **claims.pop("body", {})}
        facts = [{"kind": "column", "name": name, "type": kind, "collation": None, "nullable": 1, "generated": 0, "calculated": 0, "on_update": int(name == "updated_at")} for name, kind in (("id", "bigint(20)"), ("discount", "decimal(20,2)"), ("updated_at", "datetime(6)"))]
        self.answers = [*DISCOVERY, LIVE, facts + [{"kind": "trigger", "name": "audit"}, {"kind": "triggers_known", "value": 1}, {"kind": "references_known", "value": "0"},
                                                 {"kind": "indexed", "name": "id"},
                                                 {"kind": "table", "inherited": 0, "transactional": 1, "time_zone": "UTC"}],
                        [{"kind": "preview", "bad_rows": 2, "rows_to_change": 1}, {"kind": "sample", "key": {"id": "1"}, "old": "-1.00", "new": "0.00"}]]
        digest_of_both = checks.repairs.parse_repair(repair, check).digest(check)
        return token("preview", **{"repair_sha256": digest_of_both, **claims})

    def test_a_preview_signs_counts_and_types_and_no_row_value(self):
        encoded = self.preview()
        answer = self.run_check(encoded, operation="preview")
        self.assertEqual(answer["samples"], [{"key": {"id": "1"}, "old": "-1.00", "new": "0.00"}])
        self.assertEqual(answer["update"], {"triggers": ["audit"], "triggers_known": True})
        envelope = answer["result"]
        self.assertEqual(envelope["summary"], {"kind": "preview", "bad_rows": 2, "rows_to_change": 1, "time_zone": None,
                         "on_update": ["updated_at"], "references_known": True,      # no index, so no foreign key refers to it
                         "key": [{"name": "id", "type": "bigint(20)", "collation": None}], "column": {"name": "discount", "type": "decimal(20,2)", "collation": None}})
        self.assertNotIn("-1.00", json.dumps(envelope))
        self.assertNotIn("check_sha256", envelope["provenance"])
        with patch.dict(os.environ, {"RAG_CALLBACK_SECRET": SECRET.decode()}):
            checks.receipts.verify(envelope, operation="preview", user="alice", origin=ORIGIN)
            with self.assertRaises(checks.receipts.InvalidReceipt):
                checks.receipts.verify(envelope, operation="check", user="alice", origin=ORIGIN)

    def test_a_table_whose_facts_are_missing_or_false_as_text_is_not_repaired(self):
        for facts, message in (({"inherited": "0", "transactional": "0", "time_zone": "UTC"}, "without transactions"),
                               ({"inherited": "1", "transactional": "1", "time_zone": "UTC"}, "inherit"), (None, "without transactions")):
            encoded = self.preview()
            self.answers[2] = [row for row in self.answers[2] if row["kind"] != "table"] + ([{"kind": "table", **facts}] if facts else [])
            self.assertIn(message, self.refused(422, encoded, operation="preview"))

    def test_a_foreign_key_that_the_account_cannot_see_is_not_called_absent(self):
        encoded = self.preview()
        self.answers[2].append({"kind": "indexed", "name": "discount"})
        self.assertIs(self.run_check(encoded, operation="preview")["result"]["summary"]["references_known"], False)

    def test_a_point_in_time_takes_part_only_where_its_zone_is_known(self):
        live = {("app", "t"): {"columns": {"a": "varchar(30)", "at": "timestamp", "n": "int", "seen": "timestamp"}}}
        dialect = checks.sql.dialect_for("mysql")
        condition = {"op": "is_not_null", "args": [{"op": "column", "name": "n"}]}
        check = lambda column: checks.model.parse_check({"kind": "required_when", "namespace": "app", "table": "t", "columns": [column],
                                                         "parameters": {"condition": condition, "time_column": "seen"}})
        def zone(column, source, session):
            return checks.time_zone(check(column), checks.repairs.parse_repair({"rule": "set_column", "column": column, "source": source}, check(column)), live, dialect, session)
        self.assertIsNone(zone("a", "n", "SYSTEM"))                  # the time column is only reported
        for column, source in (("a", "at"), ("at", "a")):
            self.assertEqual(zone(column, source, "+03:30"), "+03:30")
            for session, message in (("SYSTEM", "operating system"), ("x'; --", "unusual name"), (None, "unusual name")):
                with self.assertRaisesRegex(runtime.SchemaError, message):
                    zone(column, source, session)

    def test_hidden_rows_stop_a_check(self):
        self.answers = [*DISCOVERY, [{**row, "hidden": True} if row["kind"] == "table" else row for row in LIVE]]
        self.assertIn("Row security hides rows of orders", self.refused(422))

    def test_a_preview_needs_a_token_for_this_check_and_this_rule(self):
        other = {"rule": "set_value", "column": "discount", "value": {"type": "integer", "value": "1"}}
        self.refused(403, self.preview(body={"repair": other}), operation="preview")
        self.refused(403, self.preview(body={"check": {**CHECK, "columns": ["discount"], "table": "customers"}}), operation="preview")
        self.refused(403, self.preview(repair_sha256=digest()), operation="preview")
        self.preview()
        self.refused(403, token("check", repair_sha256="e" * 64), operation="preview")
        self.refused(400, self.preview(body={"repair": {"rule": "sql", "column": "discount"}}), operation="preview")
        self.assertEqual(self.sent, [])

    # describe

    def test_describe_offers_the_databases_first(self):
        self.body = {"source": SOURCE}
        self.answers = [[DISCOVERY[0][0], {"kind": "database", "value": "app"}, {"kind": "database", "value": "second"}]]
        answer = checks.handle("describe", self.body, token("describe", database=""), ORIGIN, setup)
        self.assertEqual(answer["databases"], ["app", "second"])
        self.assertNotIn("result", answer)

    def test_describe_signs_the_live_catalog(self):
        self.body = {"source": SOURCE, "database": "app"}
        definition = "CREATE TABLE `orders` (\n  `id` int,\n  CONSTRAINT `positive` CHECK (`id` > 0)\n) ENGINE=InnoDB"
        rows = [{"kind": "table", "namespace": "app", "table": "orders", "relation_kind": "BASE TABLE"},
                {"kind": "column", "namespace": "app", "table": "orders", "name": "status", "type": "enum('a','it''s')", "nullable": True}]
        self.answers = [*DISCOVERY, rows, [{"namespace": "app", "table": "orders", "column": "status", "type": "enum('a','it''s')"}]]
        with patch.object(catalog.Client, "show_create", return_value=definition):
            envelope = self.run_check(operation="describe")["result"]
        self.assertEqual(envelope["summary"]["facts"], [{
            "namespace": "app", "table": "orders", "base_table": True, "partition": False, "enums": {"status": ["a", "it's"]},
            "checks": ["CONSTRAINT `positive` CHECK (`id` > 0)"], "foreign_keys": []}])
        self.assertEqual(envelope["summary"]["schema"]["tables"][0]["name"], "orders")
        with patch.dict(os.environ, {"RAG_CALLBACK_SECRET": SECRET.decode()}):
            checks.receipts.verify(envelope, operation="describe", user="alice", origin=ORIGIN)

    def test_a_database_without_a_default_schema_is_described_as_a_whole(self):
        discovery = {"engine": "postgresql", "version": "16", "databases": ["app"], "configured_database": "app",
                     "schemas": ["billing", "shop"], "configured_schemas": []}
        with patch.object(catalog, "read_catalog", return_value=[]) as read, patch.object(catalog, "read_enums", return_value=[]):
            checks.describe(None, SOURCE, discovery, "app", [])
        self.assertEqual(read.call_args.args[3], ["billing", "shop"])

    def test_a_foreign_key_the_engine_did_not_validate_is_reported(self):
        rows = [{"kind": "table", "namespace": "public", "table": "a", "relation_kind": "r"},
                {"kind": "constraint", "namespace": "public", "table": "a", "name": "fk", "constraint_type": "f", "columns": ["b_id"],
                 "target_namespace": "public", "target_table": "b", "target_columns": ["id"], "validated": False}]
        fact = checks.table_facts(rows, [])[0]
        self.assertEqual((fact["foreign_keys"][0]["target_table"], fact["foreign_keys"][0]["validated"]), ("b", False))
        self.assertEqual(checks.table_facts([rows[0], {**rows[1], "validated": True}], [])[0]["foreign_keys"][0]["validated"], True)

    def test_every_foreign_key_is_reported_with_its_columns_in_order(self):
        table = {"kind": "table", "namespace": "app", "table": "a", "relation_kind": "BASE TABLE"}
        part = {"kind": "fk_part", "namespace": "app", "table": "a", "name": "fk", "target_namespace": "app", "target_table": "b"}
        rows = [{**part, "column": "b_id", "target_column": "id", "ordinal": 2},
                {**part, "column": "tenant", "target_column": "tenant_id", "ordinal": 1}, table]
        self.assertEqual(checks.table_facts(rows, [])[0]["foreign_keys"], [{
            "name": "fk", "columns": ["tenant", "b_id"], "target_namespace": "app", "target_table": "b",
            "target_columns": ["tenant_id", "id"], "validated": True}])

    # HTTP and independence

    def test_the_http_route_authorizes_before_it_reads_the_request(self):
        import working_tree_sync
        server = Mock()
        with patch.object(setup, "ThreadingHTTPServer", return_value=server) as make_server, \
                patch.object(credentials, "reload_credentials"), patch.object(working_tree_sync, "read_grants", return_value=[]), \
                patch.object(setup.signal, "signal"):
            setup.serve_helper()
        handler_class = make_server.call_args.args[1]

        def post(encoded, raw, origin=ORIGIN, host="127.0.0.1:47831"):
            handler = object.__new__(handler_class)
            handler.headers = {"Content-Length": str(len(raw)), "Origin": origin, "Host": host, "Authorization": "Bearer " + encoded}
            handler.rfile, handler.path, handler._json = io.BytesIO(raw), "/runtime-data-checks/check", Mock()
            with patch.object(setup, "helper_origin", return_value=ORIGIN):
                handler.do_POST()
            return handler._json.call_args.args[0], handler.rfile.tell()

        raw = json.dumps(self.body).encode()
        for refused in (post(token("describe"), raw), post(token(), raw, origin="https://evil.test"),
                        post(token(), raw, host="evil.test"), post(token(operation="x"), raw)):
            self.assertEqual(refused, (403, 0))
        self.assertEqual(post(token(), b" " * (checks.MAX_REQUEST + 1))[0], 400)
        self.assertEqual(post(token(), b"[]")[0], 400)
        self.assertEqual(post(token(), raw)[0], 200)

    def test_the_helper_names_no_language_framework_or_data_library(self):
        # The same scan the API's tests make; their container does not have this folder.
        plugins = Path(__file__).resolve().parent.parent / "Python-Service" / "app" / "agent" / "plugins"
        names = {folder.name for kind in ("languages", "frameworks") for folder in (plugins / kind).iterdir()
                 if (folder / "__init__.py").exists()} - {"go", "frontend"}
        self.assertIn("php", names)
        names |= {"eloquent", "doctrine", "sqlalchemy", "alembic", "prisma", "typeorm", "gorm", "hibernate", "rails"}
        text = Path(checks.__file__).read_text().replace("Python-Service", "").lower()
        self.assertEqual(re.findall(r"(?<![a-z])(" + "|".join(map(re.escape, names)) + r")(?![a-z])", text), [])


if __name__ == "__main__":
    unittest.main()
