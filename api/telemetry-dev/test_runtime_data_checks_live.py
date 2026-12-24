"""Opt-in acceptance tests of data checks on disposable, isolated Docker databases.

RUN_RUNTIME_SCHEMA_LIVE=1 python3 -m unittest discover -s telemetry-dev -p test_runtime_data_checks_live.py -v
Images must already be cached; the test never pulls images or touches existing containers.

Every check goes through the helper's ``handle`` with a real token. Only the shared secret and the identity of the
reporting host are replaced.
"""
from __future__ import annotations

import json
import os
import time
import unittest
from unittest.mock import patch

import runtime_data_checks as checks
import runtime_schema as runtime
import runtime_schema_catalog as catalog
import runtime_setup as setup
import test_runtime_data_checks as unit
from test_runtime_schema_live import DisposableDatabase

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

    def handle(self, operation, database="app", check=None):
        body = {"source": self.source, "database": database, **({"check": check} if check else {})}
        claims = {key: self.source[key] for key in ("project_id", "environment", "host_id", "container_id", "image_id")}
        if check:
            claims["check_sha256"] = unit.digest(check)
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
            with self.assertRaises(Exception):
                self.admin(file.replace("ROLLBACK;", "INSERT INTO " + ("public." if self.postgres else "") + "planted VALUES ('x');"))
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
