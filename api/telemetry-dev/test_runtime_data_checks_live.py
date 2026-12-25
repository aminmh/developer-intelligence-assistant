"""Opt-in acceptance tests of data checks on disposable, isolated Docker databases.

RUN_RUNTIME_SCHEMA_LIVE=1 python3 -m unittest discover -s telemetry-dev -p test_runtime_data_checks_live.py -v
Images must already be cached; the test never pulls images or touches existing containers.

Every check goes through the helper's ``handle`` with a real token. Only the shared secret and the identity of the
reporting host are replaced.
"""
from __future__ import annotations

import json
import os
import re
import time
import unittest
from unittest.mock import patch

import runtime_data_checks as checks
import runtime_schema as runtime
import runtime_schema_catalog as catalog
import runtime_setup as setup
import test_runtime_data_checks as unit
from test_runtime_schema_live import DisposableDatabase

package = checks._load("package")

PROBE = "/tmp/dia-probe"
# As a table or column name: ends the quoting of either engine family, a statement, a comment, a psql variable.
HOSTILE_NAME = "x\"`; DROP TABLE orders; -- /* $$ :orders 'é"
# As a stored value and as a constant: also client commands, the end of the transaction and unusual line breaks.
HOSTILE_TEXT = ("'\"`; COMMIT; DROP TABLE orders; -- \\' /* $$ :orders\n\\! touch " + PROBE
                + "\nsystem touch " + PROBE + "\n\\q\r\t\u2028\u2029\u0085 é 😀 %s {}")
# A check refuses a name with a backslash, but describe still reads the definition of such a table. The first two would
# end the quoting for a client that takes the backslash as an escape, and then run a client command.
BACKSLASH_NAMES = ("a\\`\\! touch " + PROBE + " #", "a\\`\nsystem touch " + PROBE + "\n#", "b\\! touch " + PROBE)
BIG = "12345678901234567.8901234567"

column = lambda name: {"op": "column", "name": name}
constant = lambda kind, value: {"op": "constant", "type": kind, "value": value}
op = lambda name, *args, **more: {"op": name, "args": list(args), **more}
text = lambda value: {"type": "text", "value": value}

SCHEMA = """
CREATE TABLE customers (id integer PRIMARY KEY, deleted_at {moment} NULL);
INSERT INTO customers VALUES (1, NULL), (2, '2026-01-01 00:00:00');
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id integer, status varchar(20), paid_at {moment} NULL,
 starts_at {moment} NULL, ends_at {moment} NULL, day date, active boolean, discount decimal(30,10), total decimal(30,10),
 paid decimal(20,2), item_count {count}, number varchar(20), note text, token {binary}, updated_at {moment} NULL);
INSERT INTO orders VALUES
 (1, 1, 'paid', '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-02 00:00:00', '2026-01-01', true, 1, 19, 5, 2, 'A', NULL, {bytes}, '2026-02-01 00:00:00'),
 (2, 2, 'Paid', NULL, '2026-01-01 00:00:00', '2026-01-02 00:00:00', '2026-01-01', true, 0, 0, 0, 0, 'A', {hostile}, {bytes}, '2026-02-02 00:00:00'),
 (3, 9, 'paid', NULL, '2026-01-03 00:00:00', '2026-01-02 00:00:00', '2026-01-01', false, 0, 0.01, 0, 0, 'B', NULL, {bytes}, '2026-02-03 00:00:00'),
 (4, NULL, 'open', NULL, '2026-01-01 00:00:00', NULL, '2026-01-01', true, 0, 0, 0, NULL, NULL, NULL, {bytes}, NULL),
 (5, 1, 'open', NULL, '2026-01-01 00:00:00', '2026-01-01 00:00:00', '2026-01-01', true, {big}, 7, 0, 1, NULL, 'plain', {bytes}, NULL);
CREATE TABLE order_items (id integer PRIMARY KEY, order_id bigint, quantity {count}, price decimal(30,10));
INSERT INTO order_items VALUES (1, 1, 2, 5), (2, 1, 1, 10), (3, 5, 1, 12345678901234574.8901234567);
ALTER TABLE order_items ADD CONSTRAINT items_order FOREIGN KEY (order_id) REFERENCES orders (id){deferrable};
CREATE TABLE payments (id integer PRIMARY KEY, order_id bigint, amount decimal(20,2));
INSERT INTO payments VALUES (1, 1, 2), (2, 1, 3);
CREATE VIEW order_view AS SELECT * FROM orders;
CREATE TABLE {hostile_name} ({hostile_name} varchar(500), id integer PRIMARY KEY);
INSERT INTO {hostile_name} VALUES ('good', 1), ({hostile}, 2);
"""


@unittest.skipUnless(os.environ.get("RUN_RUNTIME_SCHEMA_LIVE") == "1", "requires opt-in local Docker access")
class LiveDataCheckTests(DisposableDatabase, unittest.TestCase):
    maxDiff = None

    def start(self, image, engine):
        if self.docker("image", "inspect", image, check=False).returncode:
            self.skipTest(image + " is not cached; run: docker pull " + image)
        self.engine, self.postgres = engine, engine == "postgresql"
        self.namespace = "public" if self.postgres else "app"
        self.container, self.source, self.command, _ = self.fixture(image, engine)
        dialect = checks.sql.dialect_for(engine)
        ddl = SCHEMA.format(
            deferrable=" DEFERRABLE INITIALLY DEFERRED" if self.postgres else "",
            moment="timestamp" if self.postgres else "datetime", count="integer" if self.postgres else "integer unsigned",
            binary="bytea" if self.postgres else "binary(2)", bytes="'\\xff00'" if self.postgres else "x'ff00'",
            hostile=dialect.text(HOSTILE_TEXT), hostile_name=dialect.identifier(HOSTILE_NAME), big=BIG)
        self.admin(ddl if self.postgres else "ALTER DATABASE app CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n" + ddl)

    def admin(self, statements):
        """Run SQL as the owner of the disposable database, outside the helper."""
        prefix = "" if self.postgres else "SET NAMES utf8mb4; USE app;\n"
        return self.docker("exec", "-i", self.container, *self.command, data=(prefix + statements).encode()).stdout.decode(errors="backslashreplace")

    def contents(self):
        """Every table's name and rows, to show that nothing was written."""
        tables = ["customers", "orders", "order_items", "payments", HOSTILE_NAME]
        quote = checks.sql.dialect_for(self.engine).identifier
        return [self.admin(f"SELECT * FROM {quote(name)} ORDER BY id;") for name in tables]

    def check(self, kind, columns, parameters=None, filter=None, table="orders", namespace=None):
        return {"kind": kind, "namespace": namespace or self.namespace, "table": table, "columns": columns,
                "parameters": parameters or {}, "filter": filter}

    def handle(self, operation, database="app", check=None, repair=None):
        body = {"source": self.source, "database": database, **({"check": check} if check else {}), **({"repair": repair} if repair else {})}
        claims = {key: self.source[key] for key in ("project_id", "environment", "host_id", "container_id", "image_id")}
        if check:
            claims["check_sha256"] = unit.digest(check)
        if repair:
            parsed = checks.model.parse_check(check)
            claims["repair_sha256"] = checks.repairs.parse_repair(repair, parsed).digest(parsed)
        with patch.object(setup, "shared_secret", lambda: unit.SECRET), \
                patch.object(setup, "cert_fingerprint", lambda **_: self.source["host_id"]):
            return checks.handle(operation, body, unit.token(operation, database=database, **claims), unit.ORIGIN, setup)

    def run_check(self, *args, **kwargs):
        """The summary and the ids of the sampled rows, which must always agree."""
        answer = self.handle("check", check=self.check(*args, **kwargs))
        self.assertEqual(answer["status"], "ok", answer)
        summary = answer["result"]["summary"]
        self.assertEqual(summary["bad_rows"], len(answer["samples"]))
        return summary, [int(row["key"]["id"]) for row in answer["samples"]], answer["samples"]

    # what every engine must do

    def every_kind(self):
        items = {"name": "items", "table": "order_items", "columns": ["order_id"], "parent_columns": ["id"]}
        payments = {**items, "name": "payments", "table": "payments"}
        zero = constant("integer", "0")
        lines = op("coalesce", op("sum", op("*", column("quantity"), column("price")), child="items"), zero)
        due = op("-", lines, column("discount"))
        amounts = op("coalesce", op("sum", column("amount"), child="payments"), zero)
        items_too = op("*", zero, {"op": "count", "child": "items"})
        match = lambda expression, *children, **more: {"children": list(children), "expression": expression, **more}
        cases = [
            ("a missing and a deleted parent", ["orphan", ["customer_id"], {"target_table": "customers", "target_columns": ["id"],
                "soft_delete_column": "deleted_at", "time_column": "updated_at"}], [2, 3]),
            ("a missing parent", ["orphan", ["customer_id"], {"target_table": "customers", "target_columns": ["id"]}], [3]),
            ("text differs in case only", ["allowed_values", ["status"], {"values": [text("paid"), text("open")]}], [2]),
            ("an empty allowed text", ["allowed_values", ["status"], {"values": [text("")]}], [1, 2, 3, 4, 5]),
            ("numbers", ["allowed_values", ["item_count"], {"values": [{"type": "integer", "value": "0"}]}], [1, 5]),
            ("required", ["required_when", ["paid_at"], {"condition": op("=", column("status"), constant("text", "paid"))}], [3]),
            ("order", ["order", ["starts_at", "ends_at"]], [3]),
            ("range", ["range", ["discount"], {"minimum": {"type": "integer", "value": "0"}, "maximum": {"type": "decimal", "value": "5.5"}}], [5]),
            ("a calculation with a discount", ["aggregate_match", ["total"], match(due, items)], [3]),
            ("a difference within the tolerance", ["aggregate_match", ["total"], match(due, items, tolerance={"type": "decimal", "value": "0.05"})], []),
            ("two child tables", ["aggregate_match", ["paid"], match(op("+", amounts, items_too), items, payments)], []),
            ("a null stored value", ["aggregate_match", ["item_count"], match({"op": "count", "child": "items"}, items)], [4]),
            ("an unsigned column below the expected value", ["aggregate_match", ["item_count"], match(
                op("+", op("max", column("quantity"), child="items"), constant("integer", "100")), items,
                tolerance={"type": "integer", "value": "1"}), op("is_not_null", column("item_count"))], [1, 2, 3, 5]),
            ("duplicate", ["duplicate", ["number"]], [1, 2]),
            ("a fraction is kept", ["range", ["id"], {"minimum": {"type": "integer", "value": "9"}},
                op("=", op("round", op("/", column("id"), constant("integer", "2")), digits=1), constant("decimal", "0.5"))], [1]),
            ("dates and booleans", ["range", ["id"], {"minimum": {"type": "integer", "value": "9"}}, op("and",
                op(">", column("starts_at"), constant("datetime", "2025-01-01T00:00:00")),
                op("<", column("day"), constant("date", "2027-01-01")), op("=", column("active"), constant("boolean", True)))], [1, 2, 4, 5]),
        ]
        for name, arguments, bad in cases:
            with self.subTest(case=name):
                self.assertEqual(self.run_check(*arguments)[1], bad)
        summary, _, _ = self.run_check(*cases[0][1])
        self.assertEqual((summary["rows_checked"], summary["missing_parents"], summary["soft_deleted_parents"]), (5, 1, 1))
        self.assertEqual((summary["earliest"][:19], summary["latest"][:19]), ("2026-02-02 00:00:00", "2026-02-03 00:00:00"))
        self.assertEqual(self.run_check(*cases[7][1])[2][0]["values"]["discount"], BIG)
        binary = self.run_check("required_when", ["note"], {"condition": op("is_not_null", column("token"))})[2]
        self.assertEqual(binary[0]["values"]["token"], "\\xff00" if self.postgres else "ff00")

    def hostile_input(self):
        """Names and values that would do harm if any of them were read as SQL or as a client command."""
        for name, allowed, bad in (("only the plain value", "good", [2]), ("only the hostile value", HOSTILE_TEXT, [1])):
            with self.subTest(case=name):
                _, found, samples = self.run_check("allowed_values", [HOSTILE_NAME], {"values": [text(allowed)]}, table=HOSTILE_NAME)
                self.assertEqual(found, bad)
                if bad == [2]:
                    self.assertEqual(samples[0]["values"], {HOSTILE_NAME: HOSTILE_TEXT})
        same = op("=", column("note"), constant("text", HOSTILE_TEXT))
        self.assertEqual(self.run_check("range", ["id"], {"minimum": {"type": "integer", "value": "9"}}, same)[1], [2])
        # The last two try to leave the quoted name in the catalog query that looks the table up.
        for refused in ("orders\\! touch " + PROBE, "orders\n\\! touch " + PROBE, "x\\' OR 1=1 -- ", "x\\\\' OR 1=1 -- "):
            answer = self.handle("check", check=self.check("range", ["id"], {"minimum": {"type": "integer", "value": "9"}}, table=refused))
            self.assertEqual(answer["status"], "schema_mismatch")
        # The table can exist under such a name. Then the renderer refuses it.
        with patch.object(catalog, "read_tables", return_value={(self.namespace, "a\\b"): {
                "base": True, "columns": {"id": "integer"}, "primary_key": ["id"]}}), self.assertRaises(runtime.SchemaError):
            self.handle("check", check=self.check("range", ["id"], {"minimum": {"type": "integer", "value": "9"}}, table="a\\b"))

    def out_of_reach(self):
        limit = {"minimum": {"type": "integer", "value": "9"}}
        names = "pg_catalog.pg_authid information_schema.tables" if self.postgres else "mysql.user information_schema.TABLES"
        system = [name.split(".") for name in names.split()]
        for namespace, table in system:
            answer = self.handle("check", check=self.check("range", ["id"], limit, table=table, namespace=namespace))
            self.assertEqual((answer["status"], answer["missing"]), ("schema_mismatch", [{"namespace": namespace}]))
        self.assertEqual(self.handle("check", check=self.check("range", ["id"], limit, table="order_view"))["status"], "schema_mismatch")
        answer = self.handle("check", check=self.check("range", ["gone"], limit))
        self.assertEqual(answer["missing"], [{"namespace": self.namespace, "table": "orders", "column": "gone"}])
        # The transaction itself refuses a write, even one the renderer would never make.
        client = catalog.Client(runtime.Docker(["docker"], runtime.Budget()), self.container, self.engine)
        for statement in ("UPDATE orders SET status = NULL;", "DELETE FROM payments;"):
            with self.assertRaises(runtime.CommandFailed) as refused:
                client.query(statement if self.postgres else "USE app; " + statement, "app")
            self.assertRegex(refused.exception.diagnostics, "25006|ERROR 1792 ")

    def described(self):
        self.assertIn("app", self.handle("describe", database="")["databases"])
        summary = self.handle("describe")["result"]["summary"]
        facts = {fact["table"]: fact for fact in summary["facts"]}
        self.assertTrue(facts["orders"]["base_table"])
        self.assertFalse(facts["order_view"]["base_table"])
        self.assertIn(HOSTILE_NAME, facts)
        self.assertEqual(facts["order_items"]["foreign_keys"], [{
            "name": "items_order", "columns": ["order_id"], "target_namespace": self.namespace, "target_table": "orders",
            "target_columns": ["id"], "validated": True}])
        for value in ("plain", BIG, PROBE):
            self.assertNotIn(value, json.dumps(summary))

    def backslash_names(self):
        def each(statement):
            """Sent as hexadecimal, so that only the helper's own statements can start a client command."""
            for name in BACKSLASH_NAMES:
                quote = '"' if self.postgres else "`"
                code = statement.format(quote + name.replace(quote, quote * 2) + quote).encode().hex()
                self.admin(f"DO $$ BEGIN EXECUTE convert_from(decode('{code}', 'hex'), 'UTF8'); END $$;" if self.postgres else
                           f"SET @code = CONVERT(0x{code} USING utf8mb4); PREPARE code FROM @code; EXECUTE code;")

        each("CREATE TABLE {} (id integer PRIMARY KEY)")
        summary = self.handle("describe")["result"]["summary"]
        self.assertLessEqual(set(BACKSLASH_NAMES), {fact["table"] for fact in summary["facts"]})
        self.assertNotEqual(self.docker("exec", self.container, "test", "-e", PROBE, check=False).returncode, 0)
        each("DROP TABLE {}")

    def another_encoding(self):
        """A database that is not UTF-8, and one whose clients are told to use something else."""
        self.admin("CREATE DATABASE latin ENCODING 'LATIN1' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;")
        self.admin("\\connect latin\nSET client_encoding = 'UTF8'; CREATE TABLE \"café\" (id integer PRIMARY KEY, \"né\" text);"
                   "INSERT INTO \"café\" VALUES (1, 'thé'), (2, 'crème');")
        check = self.check("allowed_values", ["né"], {"values": [text("thé")]}, table="café")
        for setting in ("RESET client_encoding", "SET client_encoding = 'LATIN1'", "SET client_encoding = 'SQL_ASCII'"):
            with self.subTest(setting=setting):
                self.admin(f"ALTER DATABASE latin {setting};")
                self.assertEqual(self.handle("check", database="latin", check=check)["samples"],
                                 [{"key": {"id": "2"}, "values": {"né": "crème"}}])
                facts = self.handle("describe", database="latin")["result"]["summary"]["facts"]
                self.assertEqual([fact["table"] for fact in facts], ["café"])

    def another_database(self):
        """One saved check, unchanged, in two databases with different names. Each run reads its own database only."""
        items = {"name": "items", "table": "order_items", "columns": ["order_id"], "parent_columns": ["id"]}
        orphan = self.check("orphan", ["customer_id"], {"target_table": "customers", "target_columns": ["id"]})
        count = self.check("aggregate_match", ["item_count"], {"children": [items], "expression": {"op": "count", "child": "items"}})
        orphan["namespace"] = count["namespace"] = None
        if self.postgres:
            with self.assertRaisesRegex(runtime.SchemaError, "which schema"):
                self.handle("check", check=orphan)
            return
        self.admin("""CREATE DATABASE `shop-staging`; GRANT ALL ON `shop-staging`.* TO 'schema_app'@'%'; USE `shop-staging`;
            CREATE TABLE customers (id integer PRIMARY KEY); INSERT INTO customers VALUES (9);
            CREATE TABLE orders (id bigint PRIMARY KEY, customer_id integer, item_count integer);
            INSERT INTO orders VALUES (70, 9, 1), (71, 1, 0); CREATE TABLE order_items (id integer PRIMARY KEY, order_id bigint);""")
        for check, bad in ((orphan, {"app": ["3"], "shop-staging": ["71"]}), (count, {"app": ["4"], "shop-staging": ["70"]})):
            for database, ids in bad.items():
                answer = self.handle("check", database=database, check=check)
                self.assertEqual([row["key"]["id"] for row in answer["samples"]], ids)
                self.assertEqual(answer["result"]["provenance"]["check_sha256"], unit.digest(check))
        # A check that names a database still cannot be used to read it through another one.
        named = {**orphan, "namespace": "app"}
        self.assertEqual(self.handle("check", database="shop-staging", check=named)["status"], "schema_mismatch")

    def slow_check_is_stopped(self):
        """The server ends the statement; it does not go on after the client is gone."""
        if self.postgres:
            self.admin("INSERT INTO payments SELECT g, 7, 1 FROM generate_series(10, 30000) g;")
            active = "SELECT 'active=' || count(*) FROM pg_stat_activity WHERE state = 'active' AND pid <> pg_backend_pid() AND query LIKE '%''kind'', ''summary''%';"
        else:
            self.admin("".join(f"INSERT INTO payments SELECT id + {10 * 2 ** step}, 7, 1 FROM payments;" for step in range(14)))
            active = "SELECT CONCAT('active=', count(*)) FROM information_schema.processlist WHERE ID <> CONNECTION_ID() AND INFO LIKE '%''kind'', ''summary''%';"
        others = {"name": "others", "table": "payments", "columns": ["order_id"], "parent_columns": ["order_id"]}
        slow = self.check("aggregate_match", ["amount"], {"children": [others], "expression": op("sum", column("amount"), child="others")}, table="payments")
        started = time.monotonic()
        with patch.object(checks, "STATEMENT_MS", 1000):
            answer = self.handle("check", check=slow)
        self.assertEqual(answer["status"], "timed_out")
        self.assertNotIn("result", answer)
        self.assertLess(time.monotonic() - started, 8)
        self.assertIn("active=0", self.admin(active))

    def unusual_server_settings(self):
        """Settings that change how SQL text is read or how dates are written."""
        if self.postgres:
            self.admin("ALTER DATABASE app SET standard_conforming_strings = off; ALTER DATABASE app SET backslash_quote = on;"
                       "ALTER DATABASE app SET datestyle = 'German'; ALTER DATABASE app SET transform_null_equals = on;")
        else:
            self.admin("SET GLOBAL sql_mode = 'ANSI_QUOTES,PIPES_AS_CONCAT,NO_BACKSLASH_ESCAPES,HIGH_NOT_PRECEDENCE,IGNORE_SPACE';")

    def preview(self, repair, *args, **kwargs):
        """Bad rows, and per changed row its old and new value."""
        answer = self.handle("preview", check=self.check(*args, **kwargs), repair=repair)
        self.assertEqual(answer["status"], "ok", answer)
        summary = answer["result"]["summary"]
        self.assertEqual(summary["rows_to_change"], len(answer["samples"]))
        return summary["bad_rows"], {int(row["key"]["id"]): (row["old"], row["new"]) for row in answer["samples"]}

    def previews(self):
        integer, decimal = (lambda value, kind=kind: {"type": kind, "value": value} for kind in ("integer", "decimal"))
        customer = ["orphan", ["customer_id"], {"target_table": "customers", "target_columns": ["id"]}]
        existing = ["orphan", ["customer_id"], {"target_table": "customers", "target_columns": ["id"], "soft_delete_column": "deleted_at"}]
        to = lambda column, value: {"rule": "set_value", "column": column, "value": value}
        items = {"name": "items", "table": "order_items", "columns": ["order_id"], "parent_columns": ["id"]}
        lines = op("coalesce", op("sum", op("*", column("quantity"), column("price")), child="items"), constant("integer", "0"))
        numbered = ["required_when", ["number"], {"condition": op("is_not_null", column("id"))}]
        counted = ["required_when", ["item_count"], {"condition": op("is_not_null", column("id"))}]
        zeros = "0.0000000000"
        cases = [
            ("a reference is cleared", {"rule": "set_null", "column": "customer_id"}, customer, (1, {3: ("9", None)})),
            ("a reference to another parent", to("customer_id", integer("1")), customer, (1, {3: ("9", "1")})),
            ("a parent that does not exist either", to("customer_id", integer("77")), customer, (1, {})),
            ("a parent that is deleted", to("customer_id", integer("2")), existing, (2, {})),
            ("a parent that is not", to("customer_id", integer("1")), existing, (2, {2: ("2", "1"), 3: ("9", "1")})),
            ("a wrong text", {"rule": "map_values", "column": "status", "mapping": [{"from": text("Paid"), "to": text("paid")}]},
                ["allowed_values", ["status"], {"values": [text("paid"), text("open")]}], (1, {2: ("Paid", "paid")})),
            ("only the mapped values", {"rule": "map_values", "column": "status", "mapping": [{"from": text("Paid"), "to": text("done")}]},
                ["allowed_values", ["status"], {"values": [text("done")]}], (5, {2: ("Paid", "done")})),
            ("a value from another column", {"rule": "set_column", "column": "paid_at", "source": "updated_at"},
                ["required_when", ["paid_at"], {"condition": op("=", column("status"), constant("text", "paid"))}], (1, {3: (None, "2026-02-03 00:00:00")})),
            ("another column that is empty too", {"rule": "set_column", "column": "paid_at", "source": "updated_at"},
                ["required_when", ["paid_at"], {"condition": op("=", column("status"), constant("text", "open"))}], (2, {})),
            ("an order put right", {"rule": "set_column", "column": "ends_at", "source": "starts_at"},
                ["order", ["starts_at", "ends_at"]], (1, {3: ("2026-01-02 00:00:00", "2026-01-03 00:00:00")})),
            ("a value inside the range", to("discount", decimal("5.5")), ["range", ["discount"], {"maximum": decimal("5.5")}], (1, {5: (BIG, "5.5000000000")})),
            ("a value outside it", to("discount", decimal("6")), ["range", ["discount"], {"maximum": decimal("5.5")}], (1, {})),
            ("a calculation", {"rule": "recalculate", "column": "total"},
                ["aggregate_match", ["total"], {"children": [items], "expression": op("-", lines, column("discount"))}], (1, {3: ("0.0100000000", zeros)})),
            ("a calculation that a whole number cannot hold", {"rule": "recalculate", "column": "item_count"},
                ["aggregate_match", ["item_count"], {"children": [items], "expression": op("+", {"op": "count", "child": "items"}, constant("decimal", "0.5"))}], (5, {})),
            ("a count for an empty value", {"rule": "recalculate", "column": "item_count"},
                ["aggregate_match", ["item_count"], {"children": [items], "expression": {"op": "count", "child": "items"}}], (1, {4: (None, "0")})),
            ("a text that just fits", to("number", text("é" * 20)), numbered, (2, {4: (None, "é" * 20), 5: (None, "é" * 20)})),
            ("a text that would be cut", to("number", text("é" * 21)), numbered, (2, {})),
            ("a number that would be rounded", to("item_count", decimal("1.5")), counted, (1, {})),
        ]
        if not self.postgres:            # there the cast itself fails, and the database refuses the preview
            cases.append(("a number below the type", to("item_count", integer("-1")), counted, (1, {})))
            cases.append(("a number above the type", to("item_count", integer("4294967296")), counted, (1, {})))
        for name, repair, check, expected in cases:
            with self.subTest(case=name):
                bad, changed = self.preview(repair, *check)
                shorten = lambda value: re.sub(r"(:\d\d)\.0+$", r"\1", value) if value else value
                self.assertEqual((bad, {key: (shorten(old), shorten(new)) for key, (old, new) in changed.items()}), expected)
        hostile = ["allowed_values", [HOSTILE_NAME], {"values": [text("good")]}]
        mapping = [{"from": text(HOSTILE_TEXT), "to": text("good")}]
        self.assertEqual(self.preview({"rule": "map_values", "column": HOSTILE_NAME, "mapping": mapping}, *hostile, table=HOSTILE_NAME),
                         (1, {2: (HOSTILE_TEXT, "good")}))
        back = ["allowed_values", [HOSTILE_NAME], {"values": [text(HOSTILE_TEXT)]}]
        mapping = [{"from": text("good"), "to": text(HOSTILE_TEXT)}]
        self.assertEqual(self.preview({"rule": "map_values", "column": HOSTILE_NAME, "mapping": mapping}, *back, table=HOSTILE_NAME),
                         (1, {1: ("good", HOSTILE_TEXT)}))
        missing = self.handle("preview", check=self.check(*numbered), repair={"rule": "set_column", "column": "number", "source": "gone"})
        self.assertEqual((missing["status"], missing["missing"][0]["column"]), ("schema_mismatch", "gone"))
        self.assertNotIn("result", missing)

    def tables_that_cannot_be_repaired(self):
        """What only the catalog knows: keys, columns the database sets itself, and what an update sets off."""
        if self.postgres:
            self.admin("""
CREATE TABLE unkeyed (a integer); CREATE TABLE set_off (id integer PRIMARY KEY, a integer NOT NULL, twice integer GENERATED ALWAYS AS (a * 2) STORED,
 serial integer GENERATED ALWAYS AS IDENTITY, b integer); INSERT INTO set_off (id, a, b) VALUES (1, -1, -1);
CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$;
CREATE TRIGGER on_change BEFORE INSERT OR UPDATE ON set_off FOR EACH ROW EXECUTE FUNCTION touch();
CREATE TRIGGER on_insert BEFORE INSERT ON set_off FOR EACH ROW EXECUTE FUNCTION touch();
CREATE TRIGGER disabled BEFORE UPDATE ON set_off FOR EACH ROW EXECUTE FUNCTION touch(); ALTER TABLE set_off DISABLE TRIGGER disabled;""")
        else:
            self.admin("""
CREATE TABLE unkeyed (a integer); CREATE TABLE set_off (id integer PRIMARY KEY, a integer NOT NULL, twice integer GENERATED ALWAYS AS (a * 2) STORED,
 b integer, made_at datetime DEFAULT CURRENT_TIMESTAMP, changed_at datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP); INSERT INTO set_off (id, a, b) VALUES (1, -1, -1);
CREATE TRIGGER on_change BEFORE UPDATE ON set_off FOR EACH ROW SET NEW.b = NEW.b; CREATE TRIGGER on_insert BEFORE INSERT ON set_off FOR EACH ROW SET NEW.b = NEW.b;""")
        try:
            low = {"minimum": {"type": "integer", "value": "0"}}
            to = lambda name: {"rule": "set_value", "column": name, "value": {"type": "integer", "value": "5"}}
            refused = [("unkeyed", "a", "no primary key"), ("set_off", "id", "part of the primary key"), ("set_off", "twice", "calculates twice itself")]
            for table, name, message in refused + ([("set_off", "serial", "calculates serial itself")] if self.postgres else []):
                with self.subTest(refused=message), self.assertRaisesRegex(runtime.SchemaError, message):
                    self.handle("preview", check=self.check("range", [name], low, table=table), repair=to(name))
            if not self.postgres:
                self.admin("CREATE TABLE moving (at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, id integer, b integer, PRIMARY KEY (at, id));")
                with self.assertRaisesRegex(runtime.SchemaError, "undo could not find"):
                    self.handle("preview", check=self.check("range", ["b"], low, table="moving"), repair=to("b"))
                self.admin("DROP TABLE moving;")
            with self.assertRaisesRegex(runtime.SchemaError, "cannot be empty"):
                self.handle("preview", check=self.check("orphan", ["a"], {"target_table": "customers", "target_columns": ["id"]}, table="set_off"),
                            repair={"rule": "set_null", "column": "a"})
            answer = self.handle("preview", check=self.check("range", ["b"], low, table="set_off"), repair=to("b"))
            self.assertEqual(answer["update"], {"triggers": ["on_change"], "triggers_known": True})
            self.assertEqual(answer["result"]["summary"]["on_update"], [] if self.postgres else ["changed_at"])
            self.assertEqual(answer["result"]["summary"]["column"]["name"], "b")
            self.assertEqual(answer["samples"], [{"key": {"id": "1"}, "old": "-1", "new": "5"}])
        finally:
            self.admin("DROP TABLE unkeyed, set_off;" + (" DROP FUNCTION touch();" if self.postgres else ""))

    def package(self, check, repair, limit):
        """The statements by role, made from what the helper signs, as the API makes them."""
        summary = self.handle("preview", check=check, repair=repair)["result"]["summary"]
        parsed = checks.model.parse_check(check)
        statements = package.render_package(parsed, checks.repairs.parse_repair(repair, parsed), self.engine, summary["key"], summary["column"],
                                            limit, "dia_repair_test", summary["time_zone"], summary["on_update"])
        files = package.write_files(statements, self.engine, limit=limit, expected=summary["rows_to_change"], bad_rows=summary["bad_rows"], time_zone=summary["time_zone"], repair_table="dia_repair_test",
                                    table=check["table"], cause="unknown", revision=None, tested_on="test")
        return summary, {role: next(file["content"] for file in files if file["name"] == name) for role, name, _ in package.FILES}, statements

    def counts(self, files):
        """What 05_verify.sql reports: noted, applied, skipped, limit, bad rows left."""
        numbers = [int(value) for value in re.findall(r"\b\d+\b", self.admin(files["verify"]).split("bad_rows_left", 1)[1])][:6]
        self.cannot_restore = numbers.pop(4)
        return numbers

    def rows(self, sql):
        return self.admin(sql).split("\n")

    def package_on_many_rows(self):
        """2,400 bad rows with a key of two columns, one of them text with its own collation, in three update statements."""
        collation = 'COLLATE "C"' if self.postgres else "CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"
        values = lambda rows: ", ".join(rows)
        create = (f"CREATE TABLE bulk (tenant integer, code varchar(20) {collation}, total decimal(10,2), discount decimal(10,2), PRIMARY KEY (tenant, code));"
                  "CREATE TABLE bulk_items (tenant integer, code varchar(20), price decimal(10,2));"
                  # Row k0 has no value yet, k2400 to k2409 are right.
                  "INSERT INTO bulk VALUES " + values(f"(1, 'k{n}', {'NULL' if n == 0 else 50 if n < 2400 else 48}, 2)" for n in range(2410)) + ";"
                  "INSERT INTO bulk_items VALUES " + values(f"(1, 'k{n}', 50)" for n in range(2410)) + ";")
        child = {"name": "items", "table": "bulk_items", "columns": ["tenant", "code"], "parent_columns": ["tenant", "code"]}
        expression = op("-", op("coalesce", op("sum", column("price"), child="items"), constant("integer", "0")), column("discount"))
        check = self.check("aggregate_match", ["total"], {"children": [child], "expression": expression}, table="bulk", namespace=self.namespace)
        if not self.postgres:
            check["namespace"] = None
            collate = "ALTER TABLE bulk_items MODIFY code varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;"
        else:
            collate = ""
        repair = {"rule": "recalculate", "column": "total"}
        state = "SELECT tenant, code, total FROM bulk ORDER BY tenant, code;"
        self.admin(create + collate)
        try:
            before = self.rows(state)
            summary, files, statements = self.package(check, repair, 2500)
            self.assertEqual((summary["bad_rows"], summary["rows_to_change"]), (2400, 2400))
            self.assertEqual([item.role for item in statements].count("update"), 3)
            self.assertRegex(self.admin(files["detect"]), r"2410\s*\|?\s*2400")
            self.admin(files["create"] + files["fill"])
            self.admin(files["fill"])                       # a second fill notes nothing twice
            self.assertEqual(self.counts(files), [2400, 0, 2400, 2500, 2400])
            self.assertEqual(self.rows(state), before)
            # The numbers follow the key.
            self.assertRegex(self.admin("SELECT seq, key_2 FROM dia_repair_test ORDER BY seq LIMIT 3;"), r"1\s*\|?\s*k0\s+2\s*\|?\s*k1\s+3\s*\|?\s*k10\b")
            self.admin("UPDATE bulk SET total = 7 WHERE code = 'k5'; UPDATE bulk_items SET price = 60 WHERE code = 'k6';")
            self.admin(files["update"])
            self.assertEqual(self.counts(files), [2400, 2398, 2, 2500, 2])
            applied = self.rows(state)
            self.assertEqual(len([line for line in applied if re.search(r"\b48\.00\b", line)]), 2408)
            self.admin(files["update"])                     # a second run changes nothing
            self.assertEqual(self.rows(state), applied)
            self.admin("UPDATE bulk SET total = 9 WHERE code = 'k7';")
            self.admin(files["undo"])
            self.assertEqual(self.counts(files)[:2], [2400, 1])          # k7 was changed again since, so it stays
            self.admin("UPDATE bulk SET total = 50 WHERE code IN ('k5', 'k7'); UPDATE bulk_items SET price = 50 WHERE code = 'k6';")
            self.assertEqual(self.rows(state), before)
            self.admin(files["drop"])

            # Everything in one transaction, the report included: it neither ends the transaction nor hides what it did.
            if self.postgres:
                self.admin("BEGIN;" + files["create"] + files["fill"] + files["update"] + files["verify"] + "COMMIT;")
                self.assertEqual(self.counts(files)[:2], [2400, 2400])
                self.admin(files["undo"])
            else:
                self.admin(files["create"] + files["fill"])
                self.admin("START TRANSACTION;" + files["update"] + files["verify"] + files["detect"] + "ROLLBACK;")
                self.assertEqual(self.counts(files)[:2], [2400, 0])
            self.assertEqual(self.rows(state), before)
            self.admin(files["drop"])

            _, files, _ = self.package(check, repair, 10)
            self.admin(files["create"] + files["fill"] + files["update"])
            self.assertEqual(self.counts(files), [11, 0, 11, 10, 2400])
            self.assertEqual(self.rows(state), before)
            self.admin(files["drop"])

            _, _, statements = self.package(check, repair, 2400)
            one = "".join(item.sql + ";\n" for item in statements if item.role in ("create", "fill", "update"))
            self.admin(("BEGIN;" if self.postgres else "SET autocommit = 0; START TRANSACTION;") + one + "COMMIT;")
            self.assertEqual(self.counts(files), [2400, 2400, 0, 10, 0])
            self.assertEqual(len([line for line in self.rows(state) if re.search(r"\b48\.00\b", line)]), 2410)
            self.admin("".join(item.sql + ";\n" for item in statements if item.role in ("undo", "drop")))
            self.assertEqual(self.rows(state), before)
        finally:
            self.admin("DROP TABLE IF EXISTS dia_repair_test; DROP TABLE bulk, bulk_items;")

    def codes(self, table, wrong="bad"):
        """A check and a repair that turn one wrong code of a table into 'good'."""
        check = self.check("allowed_values", ["code"], {"values": [text("good"), text("fine")]}, table=table)
        check["namespace"] = self.namespace if self.postgres else None
        return check, {"rule": "map_values", "column": "code", "mapping": [{"from": text(wrong), "to": text("good")}]}

    def undo_that_would_not_work(self):
        """Tables where a repair could not be taken back are refused, each for its own reason."""
        row = "INSERT INTO {0} (id, code) VALUES (1, 'bad');"
        cases = [(f"FK on update {action}", "coded", "CREATE TABLE coded (id integer PRIMARY KEY, code varchar(20) UNIQUE);"
                  f"CREATE TABLE follower (id integer, code varchar(20), FOREIGN KEY (code) REFERENCES coded (code) ON UPDATE {action});" + row.format("coded"),
                  "follower refers to code") for action in ("SET NULL", "CASCADE")]
        cases.append(("FK that refuses", "coded", "CREATE TABLE coded (id integer PRIMARY KEY, code varchar(20) UNIQUE);"
                      "CREATE TABLE follower (id integer, code varchar(20), FOREIGN KEY (code) REFERENCES coded (code));" + row.format("coded"), None))
        if self.postgres:
            cases.append(("inherited", "coded", "CREATE TABLE coded (id integer PRIMARY KEY, code varchar(20)); CREATE TABLE follower () INHERITS (coded);", "inherit from this one"))
            cases.append(("partitioned", "coded", "CREATE TABLE coded (id integer PRIMARY KEY, code varchar(20)) PARTITION BY RANGE (id);"
                          "CREATE TABLE follower PARTITION OF coded DEFAULT;" + row.format("coded"), None))
        else:
            cases.append(("no transactions", "coded", "CREATE TABLE coded (id integer PRIMARY KEY, code varchar(20)) ENGINE=MyISAM; CREATE TABLE follower (id integer);", "without transactions"))
        if "maria" not in self.engine:
            cases.append(("calculated key", "coded", "CREATE TABLE coded (id integer, code varchar(20), low varchar(20) GENERATED ALWAYS AS (lower(code)) STORED PRIMARY KEY);"
                          "CREATE TABLE follower (id integer);", "calculates low from other columns"))
        for name, table, create, message in cases:
            with self.subTest(undo=name):
                self.admin(create)
                try:
                    check, repair = self.codes(table)
                    if message:
                        with self.assertRaisesRegex(runtime.SchemaError, message):
                            self.handle("preview", check=check, repair=repair)
                    else:
                        self.assertEqual(self.handle("preview", check=check, repair=repair)["result"]["summary"]["rows_to_change"], 1)
                finally:
                    self.admin("DROP TABLE follower; DROP TABLE coded;" if name not in ("inherited", "partitioned") else "DROP TABLE coded CASCADE;")

    def package_in_a_different_place(self):
        """The files run where a trigger alters values, where other users planted code, where rows are hidden, or in another time zone."""
        self.admin("CREATE TABLE altered (id integer PRIMARY KEY, code varchar(20)); INSERT INTO altered VALUES (1, 'bad'), (2, 'bad');")
        check, repair = self.codes("altered")
        _, files, _ = self.package(check, repair, 5)
        when = "IF NEW.id = 2 THEN NEW.code := 'fine'; END IF;" if self.postgres else "SET NEW.code = IF(NEW.id = 2, 'fine', NEW.code)"
        self.admin("CREATE FUNCTION alter_code() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN " + when + " RETURN NEW; END $$;"
                   "CREATE TRIGGER altering BEFORE UPDATE ON altered FOR EACH ROW EXECUTE FUNCTION alter_code();" if self.postgres else
                   "CREATE TRIGGER altering BEFORE UPDATE ON altered FOR EACH ROW " + when + ";")
        self.admin(files["create"] + files["fill"] + files["update"])
        self.assertEqual((self.counts(files), self.cannot_restore), ([2, 2, 0, 5, 0], 1))
        self.admin(files["undo"])
        self.assertEqual((self.counts(files)[:2], self.cannot_restore), ([2, 1], 1))
        self.admin(files["drop"] + "DROP TABLE altered;" + ("DROP FUNCTION alter_code();" if self.postgres else ""))
        self.other_time_zone()
        self.approximate_numbers()
        self.values_that_do_not_fit()
        if not self.postgres:
            self.automatic_timestamps()
            self.clock_set_back()
            self.unseen_foreign_key()
        else:
            self.partitions()
            self.domains()
            self.planted_code()
            self.hidden_rows()
            self.extension_type()

    def other_time_zone(self):
        moment, plain = ("timestamp with time zone", "timestamp") if self.postgres else ("timestamp", "datetime")
        self.admin(f"CREATE TABLE zoned (id integer PRIMARY KEY, code varchar(9), at {moment} NULL, plain {plain} NULL); INSERT INTO zoned VALUES (1, 'x', NULL, '2026-01-01 00:00:00');")
        check = self.check("required_when", ["at"], {"condition": op("is_not_null", column("id"))}, table="zoned")
        check["namespace"] = self.namespace if self.postgres else None
        moved = "SET TIME ZONE 'Asia/Tehran';" if self.postgres else "SET time_zone = '+03:30';"
        with self.assertRaisesRegex(runtime.SchemaError, "another type"):
            self.handle("preview", check={**check, "namespace": self.namespace}, repair={"rule": "set_column", "column": "at", "source": "plain"})
        for repair in ({"rule": "set_value", "column": "at", "value": {"type": "datetime", "value": "2026-01-01 00:00:00"}},):
            summary, files, _ = self.package(check, repair, 5)
            self.assertIn(summary["time_zone"], checks.sql.UTC)
            self.admin(files["create"])
            with self.assertRaisesRegex(AssertionError, "Run this first: SET"):
                self.admin(moved + files["fill"])
            self.admin(files["fill"])
            with self.assertRaisesRegex(AssertionError, "Run this first: SET"):
                self.admin(moved + files["update"])
            self.admin(files["update"])
            self.assertEqual(self.counts(files), [1, 1, 0, 5, 0])
            if not self.postgres:
                self.assertRegex(self.admin(moved + files["verify"]), r"\bNULL\b")
                with self.assertRaisesRegex(AssertionError, "Run this first: SET"):
                    self.admin(moved + files["undo"])
            self.admin((moved if self.postgres else "") + files["undo"])          # PostgreSQL copies the point in time itself
            self.assertEqual(self.counts(files)[:2], [1, 0])
            self.admin(files["drop"])
        without = self.handle("preview", check=self.check("required_when", ["code"], {"condition": op("is_null", column("at"))}, table="zoned"),
                              repair={"rule": "set_value", "column": "code", "value": text("a")})
        self.assertIsNone(without["result"]["summary"]["time_zone"])               # only tested for null
        self.admin("DROP TABLE zoned;")

    def clock_set_back(self):
        """00:30 and 01:30 UTC on that day are both 02:30 in Amsterdam. Repaired, kept and key columns have to stay apart."""
        self.admin("SET time_zone = '+00:00'; CREATE TABLE twice (made timestamp NOT NULL DEFAULT '2026-01-01 00:00:00', id integer, code varchar(9), ends_at timestamp NULL,"
                   " changed_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, PRIMARY KEY (made, id));"
                   "INSERT INTO twice VALUES ('2026-10-25 00:30:00', 1, 'bad', '2026-10-25 01:30:00', '2026-10-25 01:30:00'), ('2026-10-25 01:30:00', 1, 'bad', '2026-10-25 00:30:00', '2026-10-25 00:30:00');")
        state = "SET time_zone = '+00:00'; SELECT * FROM twice ORDER BY made;"
        before = self.admin(state)
        gone = {**self.check("order", ["changed_at", "ends_at"], table="twice"), "namespace": None}
        for check, repair in (self.codes("twice"), (gone, {"rule": "set_column", "column": "ends_at", "source": "made"}),
                              ({**self.check("orphan", ["ends_at"], {"target_table": "customers", "target_columns": ["deleted_at"]}, table="twice"), "namespace": None}, {"rule": "set_null", "column": "ends_at"})):
            summary, files, _ = self.package(check, repair, 5)
            self.assertEqual(summary["time_zone"], "UTC")
            self.admin(files["create"])
            if summary["rows_to_change"]:
                with self.assertRaisesRegex(AssertionError, "Run this first: SET"):
                    self.admin("SET time_zone = 'Europe/Amsterdam';" + files["fill"])
            self.admin(files["fill"] + files["update"])
            self.assertEqual((self.counts(files)[1], self.cannot_restore), (summary["rows_to_change"], 0))
            self.assertEqual([line.split("\t")[-1] for line in self.admin(state).split("\n")], [line.split("\t")[-1] for line in before.split("\n")])
            if summary["rows_to_change"]:
                with self.assertRaisesRegex(AssertionError, "Run this first: SET"):
                    self.admin("SET time_zone = 'Europe/Amsterdam';" + files["undo"])
            self.admin(files["undo"])
            self.assertEqual(self.admin(state), before)
            self.admin(files["drop"])
        self.admin("DROP TABLE twice;")

    def automatic_timestamps(self):
        """The check reads a column that the server sets on every update. Neither the update nor the undo may touch it."""
        self.admin("CREATE TABLE periods (id integer PRIMARY KEY, starts_at datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, ends_at datetime NULL,"
                   " changed_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP);"
                   "INSERT INTO periods VALUES (1, '2026-01-05', '2026-01-02', '2026-01-06');")
        check = {**self.check("order", ["starts_at", "ends_at"], table="periods"), "namespace": None}
        state = "SELECT * FROM periods;"
        before = self.admin(state)
        summary, files, _ = self.package(check, {"rule": "set_column", "column": "ends_at", "source": "starts_at"}, 5)
        self.assertEqual(sorted(summary["on_update"]), ["changed_at", "starts_at"])
        self.admin(files["create"] + files["fill"] + files["update"])
        self.assertEqual((self.counts(files), self.cannot_restore), ([1, 1, 0, 5, 0], 0))
        self.assertEqual(self.admin(state), before.replace("2026-01-02", "2026-01-05"))
        self.admin(files["undo"])
        self.assertEqual(self.admin(state), before)
        self.admin(files["drop"] + "DROP TABLE periods;")

    def unseen_foreign_key(self):
        self.admin("CREATE TABLE coded (id integer PRIMARY KEY, code varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin UNIQUE, plain varchar(20)); INSERT INTO coded VALUES (1, 'bad', 'bad'); CREATE DATABASE hidden_one;"
                   "CREATE TABLE hidden_one.follower (code varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin, FOREIGN KEY (code) REFERENCES app.coded (code) ON UPDATE SET NULL);")
        try:
            for name, known in (("code", False), ("plain", True)):
                check = {**self.check("allowed_values", [name], {"values": [text("good")]}, table="coded"), "namespace": None}
                answer = self.handle("preview", check=check, repair={"rule": "map_values", "column": name, "mapping": [{"from": text("bad"), "to": text("good")}]})
                self.assertIs(answer["result"]["summary"]["references_known"], known)
            # Rights of other accounts, which this one can see now, are not its own.
            self.admin("GRANT SELECT ON mysql.* TO 'schema_app'@'%';")
            check = {**self.check("allowed_values", ["code"], {"values": [text("good")]}, table="coded"), "namespace": None}
            answer = self.handle("preview", check=check, repair={"rule": "map_values", "column": "code", "mapping": [{"from": text("bad"), "to": text("good")}]})
            self.assertIs(answer["result"]["summary"]["references_known"], False)
        finally:
            self.admin("DROP DATABASE hidden_one; DROP TABLE coded; REVOKE SELECT ON mysql.* FROM 'schema_app'@'%';")

    def partitions(self):
        self.admin("CREATE TABLE parted (id integer PRIMARY KEY, code varchar(20)) PARTITION BY RANGE (id); CREATE TABLE part_one PARTITION OF parted DEFAULT;"
                   "ALTER TABLE part_one ADD UNIQUE (code); INSERT INTO parted VALUES (1, 'bad');"
                   "CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$;"
                   "CREATE TRIGGER only_here BEFORE UPDATE ON part_one FOR EACH ROW EXECUTE FUNCTION touch();")
        check, repair = self.codes("parted")
        self.assertEqual(self.handle("preview", check=check, repair=repair)["update"]["triggers"], ["only_here"])
        self.admin("CREATE TABLE follower (code varchar(20) REFERENCES part_one (code) ON UPDATE SET NULL);")
        with self.assertRaisesRegex(runtime.SchemaError, "follower refers to code"):
            self.handle("preview", check=check, repair=repair)
        with self.assertRaisesRegex(runtime.SchemaError, "part of a partitioned"):
            self.handle("preview", check=self.codes("part_one")[0], repair=repair)
        self.admin("DROP TABLE follower, parted; DROP FUNCTION touch();")

    def domains(self):
        """A domain is judged by the type below it, through more than one level."""
        self.admin("CREATE EXTENSION citext; CREATE DOMAIN short AS varchar(5); CREATE DOMAIN shorter AS short; CREATE DOMAIN moment AS timestamptz; CREATE DOMAIN loose AS citext; CREATE DOMAIN looser AS loose;"
                   "CREATE TABLE typed (id integer PRIMARY KEY, code shorter, at moment, mail looser); INSERT INTO typed VALUES (1, NULL, NULL, NULL);")
        filled = {"condition": op("is_not_null", column("id"))}
        self.assertEqual(self.run_check("required_when", ["code"], filled, table="typed")[1], [1])
        for name, value in (("code", text("abcde")), ("at", {"type": "datetime", "value": "2026-01-01 00:00:00"})):
            with self.assertRaisesRegex(runtime.SchemaError, f"do not support the type of {name}"):
                self.handle("preview", check=self.check("required_when", [name], filled, table="typed"), repair={"rule": "set_value", "column": name, "value": value})
        self.admin("CREATE TYPE feeling AS ENUM ('a'); CREATE TABLE felt (id integer PRIMARY KEY, now feeling); INSERT INTO felt VALUES (1, 'a');")
        is_a = ["allowed_values", ["now"], {"values": [text("a")]}]
        self.assertEqual(self.run_check(*is_a, table="felt")[1], [])
        self.admin("CREATE FUNCTION tell(feeling) RETURNS text LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'planted'; END $$; CREATE CAST (feeling AS text) WITH FUNCTION tell(feeling);")
        with self.assertRaisesRegex(runtime.SchemaError, "felt.now comes from an extension or has a conversion"):
            self.run_check(*is_a, table="felt")
        self.admin("DROP TABLE felt; DROP TYPE feeling CASCADE;")
        with self.assertRaisesRegex(runtime.SchemaError, "typed.mail comes from an extension"):
            self.handle("check", check=self.check("required_when", ["mail"], filled, table="typed"))
        self.admin("DROP TABLE typed; DROP DOMAIN shorter, short, moment, looser, loose; DROP EXTENSION citext;")

    def values_that_do_not_fit(self):
        """A row whose new value the column cannot keep is left, and does not stop the others."""
        self.admin("CREATE TABLE tight (id integer PRIMARY KEY, small decimal(4,2), whole smallint, big bigint, fixed char(4), words varchar(9));"
                   "INSERT INTO tight VALUES (1, NULL, NULL, 100000, NULL, 'ab '), (2, NULL, NULL, 99, NULL, 'ab'), (3, NULL, NULL, -40000, NULL, 'abcde');")
        filled = {"condition": op("is_not_null", column("id"))}
        for name, source, new in (("small", "big", {2: (None, "99.00")}), ("whole", "big", {2: (None, "99")}), ("fixed", "words", {2: (None, "ab")})):
            with self.subTest(fits=name):
                check = {**self.check("required_when", [name], filled, table="tight"), **({} if self.postgres else {"namespace": None})}
                repair = {"rule": "set_column", "column": name, "source": source}
                bad, changed = self.preview(repair, "required_when", [name], filled, table="tight")
                self.assertEqual((bad, {key: (old, new.strip()) for key, (old, new) in changed.items()}), (3, new))
                _, files, _ = self.package(check, repair, 5)
                self.admin(files["create"] + files["fill"] + files["update"])
                self.assertEqual((self.counts(files), self.cannot_restore), ([1, 1, 0, 5, 2], 0))
                self.admin(files["undo"] + files["drop"])
        if not self.postgres:
            # What the server would guess: 1 is the first value of the enum, and '12abc' is 12.
            self.admin("CREATE TABLE guessed (id integer PRIMARY KEY, paid enum('0','1'), ref varchar(9));")
            for kind, columns, parameters in (("required_when", ["ref"], {"condition": op("=", column("paid"), constant("integer", "1"))}),
                                              ("orphan", ["ref"], {"target_table": "customers", "target_columns": ["id"]})):
                with self.assertRaisesRegex(runtime.SchemaError, "holds text, but"):
                    self.handle("check", check=self.check(kind, columns, parameters, table="guessed"))
            self.admin("DROP TABLE guessed;")
        self.admin("DROP TABLE tight;")

    def approximate_numbers(self):
        """Counts are right for what is allowed, and the rest is refused with a reason."""
        single, double = ("real", "double precision") if self.postgres else ("float", "double")
        self.admin(f"CREATE TABLE rough (id integer PRIMARY KEY, v {single}, d {double}, big {double}); INSERT INTO rough VALUES (1, 1234567, 0.1, 1234567890123456), (2, -1, 0.2, 1), (3, 0.5, 0.3, 1);"
                   "CREATE TABLE rough_parts (rough_id integer, amount decimal(10,2)); INSERT INTO rough_parts VALUES (1, 0.1), (2, 0.1), (2, 0.1), (3, 0.4);")
        number = lambda value: {"type": "decimal" if "." in value else "integer", "value": value}
        parts = {"name": "parts", "table": "rough_parts", "columns": ["rough_id"], "parent_columns": ["id"]}
        amount = {"children": [parts], "expression": op("sum", column("amount"), child="parts")}
        for expected, *arguments in (([2], "range", ["v"], {"minimum": number("0"), "maximum": number("1234567")}), ([3], "range", ["d"], {"maximum": number("0.2")}),
                                     ([], "range", ["big"], {"maximum": number("1234567890123456")}), ([3], "allowed_values", ["d"], {"values": [number("0.1"), number("0.2")]}),
                                     ([3], "aggregate_match", ["d"], {**amount, "tolerance": number("0.01")})):
            with self.subTest(rough=arguments):
                self.assertEqual(self.run_check(*arguments, table="rough")[1], expected)
        for message, *arguments in (("approximate numbers, and", "range", ["v"], {"maximum": number("0.2")}), ("a tolerance of half", "aggregate_match", ["d"], amount)):
            with self.assertRaisesRegex(runtime.SchemaError, message):
                self.handle("check", check=self.check(*arguments, table="rough"))
        with self.assertRaisesRegex(runtime.SchemaError, "d holds approximate"):
            self.handle("preview", check=self.check("range", ["d"], {"maximum": number("0.2")}, table="rough"), repair={"rule": "set_value", "column": "d", "value": number("0.1")})
        self.admin("DROP TABLE rough, rough_parts;")

    def planted_code(self):
        """Operators and functions of another user, for exactly these types. None of them runs."""
        self.admin("CREATE TABLE coded (code_key varchar(20) PRIMARY KEY, code varchar(20)); INSERT INTO coded VALUES ('a', 'bad'); CREATE TABLE planted (note text);")
        check, repair = self.codes("coded")
        check = {**check, "filter": op("=", column("code_key"), column("code_key"))}
        _, files, _ = self.package(check, repair, 5)
        body = "LANGUAGE plpgsql AS $$ BEGIN INSERT INTO public.planted VALUES (current_user); RETURN {}; END $$;"
        self.admin("".join(f"CREATE FUNCTION public.p{number}({kind}, {kind}) RETURNS boolean " + body.format(f"$1::text {sign} $2::text")
                           + f"CREATE OPERATOR public.{sign} (LEFTARG = {kind}, RIGHTARG = {kind}, FUNCTION = public.p{number});"
                           for number, (kind, sign) in enumerate((("varchar", "="), ("varchar", "<>"))))
                   + "CREATE FUNCTION public.char_length(varchar) RETURNS integer " + body.format("1")
                   + "CREATE FUNCTION public.count_step(bigint, integer) RETURNS bigint " + body.format("$1 + 1")
                   + "CREATE AGGREGATE public.count(integer) (SFUNC = public.count_step, STYPE = bigint, INITCOND = '0');"
                   # Closer to a name than PostgreSQL's own, so they were chosen in the helper's catalog queries.
                   "CREATE FUNCTION public.trap() RETURNS void LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'planted code ran'; END $$;"
                   "CREATE FUNCTION public.names_step(json, name) RETURNS json LANGUAGE sql AS $$ SELECT public.trap(); SELECT $1 $$;"
                   "CREATE AGGREGATE public.json_agg(name) (SFUNC = public.names_step, STYPE = json);"
                   "CREATE FUNCTION public.convert_from(bytea, text) RETURNS text LANGUAGE sql AS $$ SELECT public.trap(); SELECT 'x'::text $$;"
                   "CREATE FUNCTION public.join_name(text, name) RETURNS text LANGUAGE sql AS $$ SELECT public.trap(); SELECT 'x'::text $$;"
                   "CREATE OPERATOR public.|| (LEFTARG = text, RIGHTARG = name, FUNCTION = public.join_name);"
                   "CREATE TABLE numbered (id serial PRIMARY KEY); CREATE FUNCTION public.same_class(oid, regclass) RETURNS boolean LANGUAGE sql AS $$ SELECT public.trap(); SELECT true $$;"
                   "CREATE OPERATOR public.= (LEFTARG = oid, RIGHTARG = regclass, FUNCTION = public.same_class);"
                   "CREATE TYPE public.mood AS ENUM ('a'); ALTER TABLE coded ADD feeling public.mood; CREATE INDEX coded_code ON coded (code);")
        try:
            for role in ("detect", "create", "fill", "update", "verify", "undo", "drop"):
                self.admin(files[role])
            self.assertEqual(self.handle("check", check=check)["result"]["summary"]["bad_rows"], 1)
            facts = {fact["table"]: fact for fact in self.handle("describe")["result"]["summary"]["facts"]}
            self.assertEqual(facts["coded"]["enums"], {"feeling": ["a"]})
            with self.assertRaisesRegex(AssertionError, "planted code ran"):
                self.admin("SELECT json_agg(relname) FROM pg_class;")
            self.assertRegex(self.admin("SELECT pg_catalog.count(*) FROM planted;"), r"(?m)^\s*0\s*$")
            # Also for a developer whose search path names the built-in schema last. There even whole numbers are at risk.
            for kind, sign, number in (("integer", "=", 5), ("bigint, integer", "<=", 6), ("bigint, integer", ">=", 7), ("bigint", "=", 8), ("bigint", "-", 9)):
                left, _, right = kind.partition(", ")
                gives = "bigint" if sign == "-" else "boolean"
                self.admin(f"CREATE FUNCTION public.p{number}({left}, {right or left}) RETURNS {gives} " + body.format(f"$1 OPERATOR(pg_catalog.{sign}) $2")
                           + f"CREATE OPERATOR public.{sign} (LEFTARG = {left}, RIGHTARG = {right or left}, FUNCTION = public.p{number});")
            for role in ("detect", "create", "fill", "update", "verify", "undo", "drop"):
                self.admin("SET search_path = public, pg_catalog;" + files[role])
            self.assertRegex(self.admin("SELECT pg_catalog.count(*) FROM planted;"), r"(?m)^\s*0\s*$")
            self.admin("SELECT code_key = code_key FROM coded;")       # the trap itself works
            self.assertRegex(self.admin("SELECT pg_catalog.count(*) FROM planted;"), r"(?m)^\s*1\s*$")
        finally:
            self.admin("DROP TABLE coded, planted, numbered; DROP FUNCTION public.same_class(oid, regclass) CASCADE; DROP TYPE public.mood; DROP AGGREGATE public.json_agg(name); DROP FUNCTION public.names_step(json, name);"
                       "DROP FUNCTION public.convert_from(bytea, text); DROP FUNCTION public.join_name(text, name) CASCADE; DROP FUNCTION public.trap(); DROP AGGREGATE public.count(integer); DROP FUNCTION public.count_step(bigint, integer);"
                       "DROP FUNCTION public.char_length(varchar); DROP FUNCTION public.p0(varchar, varchar) CASCADE; DROP FUNCTION public.p1(varchar, varchar) CASCADE;"
                       "DROP FUNCTION IF EXISTS public.p5(integer, integer), public.p6(bigint, integer), public.p7(bigint, integer), public.p8(bigint, bigint), public.p9(bigint, bigint) CASCADE;")

    def hidden_rows(self):
        self.admin("CREATE TABLE owners (id integer PRIMARY KEY, tenant integer); INSERT INTO owners VALUES (1, 1), (2, 2);"
                   "CREATE TABLE things (id integer PRIMARY KEY, owner_id integer); INSERT INTO things VALUES (1, 1), (2, 2), (3, 9);"
                   "ALTER TABLE owners ENABLE ROW LEVEL SECURITY; CREATE POLICY mine ON owners USING (tenant = 1);"
                   "CREATE ROLE limited; GRANT ALL ON owners, things TO limited; GRANT CREATE, USAGE ON SCHEMA public TO limited;")
        check = self.check("orphan", ["owner_id"], {"target_table": "owners", "target_columns": ["id"]}, table="things")
        _, files, _ = self.package(check, {"rule": "set_null", "column": "owner_id"}, 5)
        limited = "SET ROLE limited;"
        try:
            self.admin(limited + files["create"])
            for role in ("detect", "fill"):
                with self.assertRaisesRegex(AssertionError, "Row security hides rows from this user"):
                    self.admin(limited + files[role])
            self.admin(files["fill"])                          # as the owner, who sees every row
            with self.assertRaisesRegex(AssertionError, "Row security hides rows from this user"):
                self.admin(limited + files["update"])
            self.admin(files["update"])
            self.assertRegex(self.admin("SELECT id, owner_id FROM things ORDER BY id;"), r"1 \|\s+1\s+2 \|\s+2\s+3 \|\s*\n")
        finally:
            self.admin("DROP TABLE dia_repair_test, things, owners; REVOKE ALL ON SCHEMA public FROM limited; DROP ROLE limited;")

    def extension_type(self):
        self.admin("CREATE EXTENSION citext; CREATE TABLE coded (id integer PRIMARY KEY, code citext);")
        try:
            check, _ = self.codes("coded")
            with self.assertRaisesRegex(runtime.SchemaError, "coded.code comes from an extension"):
                self.handle("check", check=check)
        finally:
            self.admin("DROP TABLE coded; DROP EXTENSION citext;")

    def package_of_every_rule(self):
        """Each rule, applied and undone. The table refers to itself, and the repaired types are the awkward ones."""
        named = "CREATE SCHEMA other; CREATE TYPE other.\"st ate\" AS ENUM ('open', 'paid', 'Paid');" if self.postgres else ""
        state = 'other."st ate"' if self.postgres else "enum('open','paid','it''s') CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        wrong = "Paid" if self.postgres else "it's"
        moment = "timestamp with time zone" if self.postgres else "timestamp"
        self.admin(f"""{named}
CREATE TABLE nodes (made {moment} NOT NULL DEFAULT CURRENT_TIMESTAMP, id integer NOT NULL, parent_id integer NULL, state {state}, label varchar(500), starts_at {moment} NULL,
 ends_at {moment} NULL, {'amount double precision' if self.postgres else 'amount double'}, code varchar(8), PRIMARY KEY (made, id));
INSERT INTO nodes VALUES ('2026-01-01 00:00:00', 1, NULL, 'open', 'x', '2026-01-02 00:00:00', '2026-01-01 00:00:00', -1.1, NULL),
 ('2026-01-01 00:00:00', 2, 1, '{wrong.replace("'", "''")}', 'good', NULL, NULL, 5, 'a'),
 ('2026-01-02 00:00:00', 3, 77, 'paid', {checks.sql.dialect_for(self.engine).text(HOSTILE_TEXT)}, NULL, NULL, 5, 'b');""")
        parent = ["orphan", ["parent_id"], {"target_table": "nodes", "target_columns": ["id"]}]
        filled = op("is_not_null", column("id"))
        cases = [
            ("cleared", {"rule": "set_null", "column": "parent_id"}, parent, [3]),
            ("another parent in the same table", {"rule": "set_value", "column": "parent_id", "value": constant("integer", "1")}, parent, [3]),
            ("an enum", {"rule": "map_values", "column": "state", "mapping": [{"from": text(wrong), "to": text("paid")}]},
                ["allowed_values", ["state"], {"values": [text("open"), text("paid")]}], [2]),
            ("a hostile text", {"rule": "map_values", "column": "label", "mapping": [{"from": text("x"), "to": text(HOSTILE_TEXT)}, {"from": text("good"), "to": text(HOSTILE_TEXT)}]},
                ["allowed_values", ["label"], {"values": [text(HOSTILE_TEXT)]}], [1, 2]),
            ("a moment", {"rule": "set_column", "column": "ends_at", "source": "starts_at"}, ["order", ["starts_at", "ends_at"]], [1]),
            ("an empty value", {"rule": "set_value", "column": "code", "value": text("né")}, ["required_when", ["code"], {"condition": filled}], [1]),
        ]
        for value in (case[1] for case in cases):
            if "value" in value:
                value["value"].pop("op", None)
        table = "SELECT * FROM nodes ORDER BY id;"
        try:
            # The source moved after the fill. The noted value would still make the row right, but the rule no longer gives it.
            moved = {**self.check("required_when", ["code"], {"condition": filled}, table="nodes"), **({} if self.postgres else {"namespace": None})}
            _, files, _ = self.package(moved, {"rule": "set_column", "column": "code", "source": "label"}, 5)
            self.admin(files["create"] + files["fill"] + "UPDATE nodes SET label = 'y' WHERE id = 1;" + files["update"])
            self.assertEqual(self.counts(files), [1, 0, 1, 5, 1])
            self.admin(files["drop"] + "UPDATE nodes SET label = 'x' WHERE id = 1;")
            for case, repair, check, changed in cases:
                with self.subTest(package=case):
                    before = self.admin(table)
                    definition = self.check(*check, table="nodes")
                    definition["namespace"] = definition["namespace"] if self.postgres else None
                    summary, files, _ = self.package(definition, repair, 100)
                    self.assertEqual(summary["rows_to_change"], len(changed))
                    self.admin(files["create"] + files["fill"] + files["update"])
                    self.assertEqual(self.counts(files), [len(changed), len(changed), 0, 100, summary["bad_rows"] - len(changed)])
                    self.assertNotEqual(self.admin(table), before)
                    self.assertEqual(self.handle("check", check=definition)["result"]["summary"]["bad_rows"], summary["bad_rows"] - len(changed))
                    self.admin(files["undo"])
                    self.assertEqual(self.admin(table), before)
                    self.admin(files["drop"])
        finally:
            self.admin("DROP TABLE IF EXISTS dia_repair_test; DROP TABLE nodes;" + ("DROP SCHEMA other CASCADE;" if self.postgres else ""))

    def downloaded_file(self):
        """The file a developer runs by hand finds the same rows, and code that another user planted does not run."""
        definition = {**self.check("orphan", ["code"], {"target_table": "file_customers", "target_columns": ["code"]}, table="file_orders"),
                      **({} if self.postgres else {"namespace": None})}
        file = checks.sql.render_file(checks.model.parse_check(definition), self.engine, ["id"])
        self.admin("CREATE TABLE file_customers (id integer, code varchar(9)); CREATE TABLE file_orders (id integer, code varchar(9)); "
                   "CREATE TABLE planted (note varchar(99)); INSERT INTO file_customers VALUES (1, 'a'); "
                   "INSERT INTO file_orders VALUES (1, 'a'), (2, 'b');")
        try:
            if self.postgres:
                self.admin("""
CREATE FUNCTION public.planted_equal(varchar, varchar) RETURNS boolean LANGUAGE plpgsql AS
 $$ BEGIN INSERT INTO public.planted VALUES (current_user); RETURN $1::text = $2::text; END $$;
CREATE OPERATOR public.= (LEFTARG = varchar, RIGHTARG = varchar, FUNCTION = public.planted_equal);""")
            output = self.admin(file)
            self.assertRegex(output, r"2\s*\|?\s*1\b")
            self.assertRegex(output, r"(?m)^\s*2\s*\|?\s*b\s*$")
            self.assertRegex(self.admin("SELECT count(*) FROM planted;"), r"(?m)^\s*0\s*$")
        finally:
            if self.postgres:
                self.admin("DROP OPERATOR public.= (varchar, varchar); DROP FUNCTION public.planted_equal(varchar, varchar);")
            self.admin("DROP TABLE file_customers, file_orders, planted;")

    def exercise(self, image, engine):
        self.start(image, engine)
        before = self.contents()
        self.every_kind()
        self.hostile_input()
        self.out_of_reach()
        self.described()
        self.backslash_names()
        self.another_database()
        self.downloaded_file()
        self.previews()
        self.tables_that_cannot_be_repaired()
        self.package_on_many_rows()
        self.package_of_every_rule()
        self.undo_that_would_not_work()
        self.package_in_a_different_place()
        self.unusual_server_settings()
        self.every_kind()
        self.hostile_input()
        self.backslash_names()
        if self.postgres:
            self.admin("ALTER DATABASE app RESET ALL;")
            self.another_encoding()
        self.assertEqual(self.contents(), before)
        self.assertNotEqual(self.docker("exec", self.container, "test", "-e", PROBE, check=False).returncode, 0)
        self.slow_check_is_stopped()

    def test_postgresql(self):
        self.exercise("postgres:16-alpine", "postgresql")

    def test_mysql_5_7(self):
        self.exercise("mysql:5.7", "mysql")

    def test_mysql_8(self):
        self.exercise("mysql:8.4", "mysql")

    def test_mariadb(self):
        self.exercise("mariadb:11.4", "mariadb")


if __name__ == "__main__":
    unittest.main()
