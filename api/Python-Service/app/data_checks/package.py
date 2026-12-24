"""The repair as numbered SQL files that a developer reviews and runs. DIA never runs them.

The package is an ordered list of single statements, each with a role. Every statement is safe on its own and correct when a
tool runs all of them in one transaction, so a migration tool can carry the same list
(.archcore/data-repair/data-checks-and-repair.spec.md, clauses 42 to 56).

The repair table keeps the old and the new value of each row. An update changes a row only while it still has the old value
and the rule still gives the new one, and it marks the row in the same statement. The undo works the same way back.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import Check
from .repair import Repair
from .sql import FILE_LIMIT, ROW, RenderError, _Change, dialect_for, render_detection

MAX_ROWS, BATCH = 100_000, 1_000
NOTE = "n"                                 # alias of a row of the repair table

# File per role, in the order in which they are run. The last one is run later, or never.
FILES = (
    ("detect", "01_detect.sql", "Counts and lists the bad rows. It only reads."),
    ("create", "02_create.sql", "Creates the repair table, which keeps the old and the new value of each row."),
    ("fill", "03_fill.sql", "Notes what would change. The table to repair is only read."),
    ("update", "04_update.sql", "Changes the noted rows, at most {batch} in one statement. A row that changed since is left alone."),
    ("verify", "05_verify.sql", "Counts what was changed, what was skipped, and which bad rows are left. It only reads."),
    ("undo", "06_undo.sql", "Puts the old values back. Run it only to take the repair back."),
    ("drop", "99_drop.sql", "Removes the repair table. After this there is no undo."),
)


@dataclass(frozen=True)
class Statement:
    role: str
    sql: str


def render_package(check: Check, repair: Repair, engine: str, key: list[dict[str, Any]], column: dict[str, Any], limit: int,
                   repair_table: str) -> list[Statement]:
    """``key`` and ``column`` are the name, type and collation of the primary key and the repaired column in the live catalog."""
    if not 1 <= limit <= MAX_ROWS:
        raise RenderError(f"A repair can change at most {MAX_ROWS:,} rows. Add a filter to the check, so that the work is split.")
    keys = [part["name"] for part in key]
    change = _Change(check, repair, engine, keys, {part["name"]: part["type"] for part in [*key, column]}, connected=True)
    renderer, dialect = change.renderer, change.renderer.dialect
    notes = renderer.table(check.table[0], repair_table)
    names = [f"key_{number}" for number in range(1, len(keys) + 1)]
    note = lambda name: f"{NOTE}.{name}"

    fields = [dialect.sequence, *(f"{name} {dialect.declared(part)} NULL" for name, part in zip(names, key)),
              f"old_value {dialect.declared(column)} NULL", f"new_value {dialect.declared(column)} NULL",
              f"applied_at {dialect.moment} NULL"]
    # One row more than the limit is enough to show that there are too many, and then nothing is changed.
    found = (f"SELECT {', '.join(renderer.column(ROW, name) for name in keys)}, {change.old}, {change.new}\n"
             f"FROM {change.rows()}\nWHERE {change.mended()} AND NOT EXISTS (SELECT 1 FROM {notes} AS {NOTE})")
    order = ", ".join(renderer.column(ROW, name) for name in keys)

    same_row = " AND ".join(f"{renderer.column(ROW, name)} = {note(kept)}" for name, kept in zip(keys, names))
    text = dialect.is_text(column["type"])
    same = lambda left, right: dialect.same(dialect.exact(left), dialect.exact(right)) if text else dialect.same(left, right)
    still = _Change(check, repair, engine, keys, {part["name"]: part["type"] for part in [*key, column]}, connected=True,
                    updating=True, new=note("new_value"))
    allowed = f"{note('applied_at')} IS NULL AND {same(still.old, note('old_value'))} AND {still.holds(same)}"
    changed_back = f"{note('applied_at')} IS NOT NULL AND {same(still.old, note('new_value'))}"

    def batches(target: str, value: str, mark: str, condition: str, guarded: bool) -> list[str]:
        statements = []
        for first in range(1, limit + 1, BATCH):
            # Open at the end: a server can number the rows with gaps.
            last = "" if first + BATCH > limit else f" AND {note('seq')} < {first + BATCH}"
            statements.append(dialect.update_and_mark(
                renderer.source(), target, value, notes, NOTE, mark, same_row,
                f"{note('seq')} >= {first}{last} AND {condition}", limit if guarded else None))
        return statements

    target = dialect.identifier(column["name"])
    left = f"(SELECT COUNT(*) FROM {renderer.source()} WHERE {renderer.scope()} AND {renderer.bad()})"
    return [
        *(Statement("detect", sql) for sql in render_detection(check, engine, keys)),
        Statement("create", f"CREATE TABLE {notes} (\n  " + ",\n  ".join(fields) + "\n)"),
        *(Statement("fill", sql) for sql in dialect.fill(notes, [*names, "old_value", "new_value"], found, order, limit + 1)),
        *(Statement("update", sql) for sql in batches(target, note("new_value"), "CURRENT_TIMESTAMP", allowed, True)),
        Statement("verify", f"SELECT COUNT(*) AS noted_rows, COUNT({note('applied_at')}) AS applied_rows,\n"
                            f"  COUNT(*) - COUNT({note('applied_at')}) AS skipped_rows, {limit} AS row_limit,\n"
                            f"  {left} AS bad_rows_left\nFROM {notes} AS {NOTE}"),
        *(Statement("undo", sql) for sql in batches(target, note("old_value"), "NULL", changed_back, False)),
        Statement("drop", f"DROP TABLE {notes}"),
    ]


def write_files(statements: list[Statement], engine: str, *, limit: int, expected: int, repair_table: str, table: str,
                cause: str, revision: str | None, tested_on: str) -> list[dict[str, str]]:
    """The canonical form: a guide, and one numbered SQL file per role."""
    dialect = dialect_for(engine)
    files = [{"name": "00_README.md", "content": _guide(limit=limit, expected=expected, repair_table=repair_table, table=table,
                                                       cause=cause, revision=revision, tested_on=tested_on, engine=dialect.name)}]
    for role, name, purpose in FILES:
        own = [statement.sql + ";\n" for statement in statements if statement.role == role]
        reads = role in ("detect", "verify")
        files.append({"name": name, "content": "\n".join([
            f"-- {purpose.format(batch=f'{BATCH:,}')}", *([dialect.read_only] if reads else [""]), *own, *(["ROLLBACK;\n"] if reads else [])])})
    return files


def _guide(**facts: Any) -> str:
    cause = {
        "fixed": f"The cause is recorded as fixed in `{facts['revision']}`. Make sure that this is deployed where you run the repair.",
        "not_fixed": "**The cause is not fixed.** New bad rows will appear after this repair. Fix the cause and deploy it first.",
        "unknown": "**It is not known whether the cause is fixed.** If it is not, new bad rows will appear after this repair. Find out first.",
    }[facts["cause"]]
    shown = lambda name: name.replace("`", "'")
    return f"""# Repair of `{shown(facts['table'])}`

For {facts['engine']}. Developer Assistant wrote these files and does not run them. Review them, and have a backup.

{cause}

## Before you run it

- The preview on {facts['tested_on']} found {facts['expected']:,} rows to change. Run `01_detect.sql` where the repair will run and compare.
- The package changes at most {facts['limit']:,} rows. If there are more, `04_update.sql` changes nothing. Then ask for a package with
  a higher limit, or split the work with a filter.
- The update skips application code: model hooks, caches and search indexes do not notice it. Triggers and automatic
  timestamps of the table do run.

## Order

{chr(10).join(f"{number}. `{name}`: {purpose.format(batch=f'{BATCH:,}')}" for number, (_, name, purpose) in enumerate(FILES[:5], 1))}

Stop at the first error. In `05_verify.sql`, `noted_rows` is what the fill found, and `skipped_rows` were noted but not
changed, because they changed in the meantime or because there were more rows than the limit.

## Afterwards

- To take the repair back, run `06_undo.sql`. It leaves a row alone that was changed again since. The database refuses it
  where an old value breaks a constraint, such as a foreign key.
- The table `{facts['repair_table']}` holds copies of real values. When you no longer need the undo, run `99_drop.sql`.
"""
