"""Opt-in: random tables, checks and repairs on disposable databases, each previewed, applied and undone.

After every step the whole table is compared. A repair may change only the previewed rows and only its own column, the
reported counts have to be true, and an undo has to bring back exactly what was there. Run with RUN_RUNTIME_SCHEMA_LIVE=1.
RANDOM_REPAIR_SECONDS sets the time per database, and RANDOM_REPAIR_SEED repeats a run that failed.
"""
import os
import random
import time
import unittest
from collections import Counter

import runtime_schema as runtime
import test_runtime_data_checks_live as live

checks = live.checks
SECONDS = int(os.environ.get("RANDOM_REPAIR_SECONDS", "30"))
WORDS = ["", " ", "a", "A", "a ", "é", "É", "ß", "x'y", "back\\slash", "%", "good", "Good", "good ", "日本", "tab\there", "0", "00", "NULL"]
NUMBERS = ["0", "-0.01", "0.01", "1", "-1", "99999999.99", "-99999999.99", "12.30", "7"]
INTEGERS = ["0", "1", "-1", "2147483647", "-2147483648", "7"]
# In October two of these are the same time in Amsterdam, and the one in March does not exist there.
MOMENTS = ["2026-01-01 00:00:00", "2026-10-25 00:30:00", "2026-10-25 01:30:00", "2026-03-29 01:30:00", "1999-12-31 23:59:59", "2037-12-31 00:00:00"]
MOODS = ["good", "it's", "better"]
KEYS = {"integer": [str(number) for number in range(-3, 9)], "varchar(10)": ["a", "b", "c d", "é", "x'", "10", "9", "z z", "q", "w"],
        "decimal(8,2)": ["0.10", "1.00", "-2.50", "3.33", "4.00", "5.05", "6.60", "7", "8", "9"]}


@unittest.skipUnless(os.environ.get("RUN_RUNTIME_SCHEMA_LIVE") == "1", "Set RUN_RUNTIME_SCHEMA_LIVE=1 to use disposable databases")
class RandomRepairTests(unittest.TestCase):
    def one_database(self, image, engine):
        seed = int(os.environ.get("RANDOM_REPAIR_SEED") or random.SystemRandom().randrange(10 ** 9))
        database = live.LiveDataCheckTests()
        self.addCleanup(database.doCleanups)
        database.start(image, engine)
        run = Run(database, random.Random(seed))
        done, end = Counter(), time.monotonic() + SECONDS
        while time.monotonic() < end:
            with self.subTest(engine=engine, seed=seed, round=sum(done.values()) + 1):
                try:
                    done[run.once(self)] += 1
                except AssertionError:
                    done["failed"] += 1
                    raise
        self.assertGreater(done["applied"], SECONDS / 15, f"Too few repairs to mean anything: {dict(done)}")

    def test_postgresql(self):
        self.one_database("postgres:16-alpine", "postgresql")

    def test_mysql(self):
        self.one_database("mysql:8.4", "mysql")

    def test_mariadb(self):
        self.one_database("mariadb:11.4", "mariadb")


class Run:
    def __init__(self, database, choice):
        self.database, self.choice, self.postgres = database, choice, database.postgres
        pg = self.postgres
        self.zone = "SET TIME ZONE 'UTC';" if pg else "SET time_zone = '+00:00';"
        self.columns = {  # name: type, values, type of a constant
            "t": ("varchar(12)", WORDS, "text"), "c": ("char(6)", [word for word in WORDS if len(word) <= 6], "text"), "x": ("text", WORDS, "text"),
            "e": ("mood" if pg else "enum('good','it''s','better')", MOODS, "text"),
            "n": ("decimal(10,2)", NUMBERS, "decimal"), "i": ("integer", INTEGERS, "integer"), "s": ("smallint", ["0", "-1", "32767"], "integer"),
            "p": ("timestamp" if pg else "datetime", MOMENTS, "datetime"), "z": ("timestamp with time zone" if pg else "timestamp", MOMENTS, "datetime"),
            "d": ("date", [moment[:10] for moment in MOMENTS], "date"), "f": ("double precision" if pg else "double", NUMBERS, "decimal")}
        if pg:
            database.admin("CREATE TYPE mood AS ENUM ('good', 'it''s', 'better');")

    def literal(self, value):
        return "NULL" if value is None else "'" + (value if self.postgres else value.replace("\\", "\\\\")).replace("'", "''") + "'"

    def constant(self, name, value):
        kind = self.columns[name][2]
        return {"type": "decimal" if kind == "decimal" else kind, "value": value}

    def new_table(self):
        choice, key = self.choice, self.choice.choice(list(KEYS))
        rows = [[value, *(choice.choice([None, *values]) for _, values, _ in self.columns.values()), choice.choice(MOMENTS[1:3]), "kept"]
                for value in choice.sample(KEYS[key], choice.randint(1, 9))]
        automatic = "" if self.postgres else " ON UPDATE CURRENT_TIMESTAMP"
        self.database.admin(f"""{self.zone} DROP TABLE IF EXISTS dia_repair_test; DROP TABLE IF EXISTS mixed;
CREATE TABLE mixed (k {key} PRIMARY KEY, {', '.join(f'{name} {kind} NULL' for name, (kind, _, _) in self.columns.items())},
 changed_at timestamp NULL DEFAULT NULL{automatic}, kept varchar(9)){'' if self.postgres else ' CHARACTER SET utf8mb4'};
INSERT INTO mixed VALUES {', '.join('(' + ', '.join(map(self.literal, row)) + ')' for row in rows)};""")

    def rows(self):
        """Every value as the bytes of its text, so that nothing is lost on the way. The mark keeps an empty text in its place."""
        names = ["k", *self.columns, "changed_at", "kept"]
        shown = [f"COALESCE('+' || encode(convert_to(({name})::text, 'UTF8'), 'hex'), '-')" if self.postgres else
                 f"COALESCE(CONCAT('+', HEX(CAST({name} AS BINARY))), '-')" for name in names]
        glue = " || ' ' || ".join(shown) if self.postgres else f"CONCAT_WS(' ', {', '.join(shown)})"
        text = self.database.admin(f"{self.zone} SELECT CONCAT('row ', {glue}) AS line FROM mixed ORDER BY k;")
        return [dict(zip(names, line.split()[1:], strict=True)) for line in text.split("\n") if line.strip().startswith("row ")]

    def check_and_repair(self):
        choice = self.choice
        name, other = choice.sample(list(self.columns), 2)
        group = next((group for group in ("tcx", "nis", "pd") if name in group), name)
        if len(group) > 1 and choice.random() < 0.8:          # a copy between other columns is refused
            other = choice.choice([item for item in group if item != name])
        value = lambda: self.constant(name, choice.choice(self.columns[name][1]))
        filled = {"condition": {"op": "is_not_null", "args": [{"op": "column", "name": "kept"}]}}
        copy = {"rule": "set_column", "column": name, "source": other}
        options = [("required_when", [name], filled, {"rule": "set_value", "column": name, "value": value()}),
                   ("required_when", [name], filled, copy), ("order", [name, other], {}, copy)]
        if self.columns[name][2] in ("decimal", "integer"):
            options.append(("range", [name], {"minimum": {"type": "integer", "value": "0"}}, {"rule": "set_value", "column": name, "value": value()}))
        if self.columns[name][2] not in ("date", "datetime"):
            values = choice.sample(self.columns[name][1], len(self.columns[name][1]))
            allowed, wrong = values[:1], values[1:choice.randint(2, len(values))]
            options.append(("allowed_values", [name], {"values": [self.constant(name, item) for item in allowed]}, {
                "rule": "map_values", "column": name, "mapping": [{"from": self.constant(name, item), "to": self.constant(name, allowed[0])} for item in wrong]}))
        kind, columns, parameters, repair = choice.choice(options)
        check = self.database.check(kind, columns, parameters, table="mixed")
        return ({**check, "namespace": None} if not self.postgres else check), repair

    def once(self, test):
        self.new_table()
        check, repair = self.check_and_repair()
        before = self.rows()
        try:
            summary, files, _ = self.database.package(check, repair, 50)
        except runtime.SchemaError:
            return "refused"
        told = f"{check} {repair} {summary}"
        self.database.admin(self.zone + files["create"] + files["fill"] + files["update"])
        noted, applied, skipped, _, left = self.database.counts(files)
        after = self.rows()
        test.assertEqual([row["k"] for row in after], [row["k"] for row in before], told)
        changed = [{name for name in old if old[name] != new[name]} for old, new in zip(before, after) if old != new]
        test.assertLessEqual(set().union(*changed), {repair["column"]}, told)
        expected = summary["rows_to_change"]
        test.assertEqual((len(changed), noted, applied, skipped, self.database.cannot_restore), (expected, expected, expected, 0, 0), told)
        again = self.database.handle("check", check=check)["result"]["summary"]["bad_rows"]
        test.assertEqual((left, again), (summary["bad_rows"] - expected,) * 2, told)
        self.database.admin(self.zone + files["undo"])
        test.assertEqual(self.rows(), before, told)
        return "applied" if expected else "nothing to change"


if __name__ == "__main__":
    unittest.main()
