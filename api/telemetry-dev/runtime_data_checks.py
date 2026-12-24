"""Data checks on the desktop helper: describe a reporting database, or count and sample the rows that fail one check.

The helper takes a check, never SQL. It validates the check and renders the statements itself, with the package the API
uses, and runs them in a read-only transaction that the database server ends when it takes too long
(.archcore/data-repair/data-checks-and-repair.spec.md, clauses 26-30).
"""
from __future__ import annotations

import hmac
import importlib.util
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import runtime_schema as runtime
import runtime_schema_catalog as catalog
from runtime_schema import SchemaError

PREFIX = "runtime-data-check-"
MAX_REQUEST = 256 * 1024
STATEMENT_MS, LOCK_MS, TOTAL_SECONDS, MAX_OUTPUT = 10_000, 2_000, 30, 1024 * 1024
TOKEN_SECONDS = 120

_PACKAGE = Path(__file__).resolve().parent.parent / "Python-Service" / "app" / "data_checks"
_FIELDS = {"describe": {"source", "database", "schemas"}, "check": {"source", "database", "check"},
           "preview": {"source", "database", "check", "repair"}}
_FOREIGN_KEY = ("name", "columns", "target_namespace", "target_table", "target_columns")
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}:\d{2}(\.\d{1,9})?([+-]\d{2}(:?\d{2})?)?)?")
_ZONE = re.compile(r"[A-Za-z0-9_+:/-]{1,64}")
_TOO_SLOW = "The check took too long and was stopped. Add a filter that covers fewer rows and run it again."
_MESSAGES = {
    "slow": _TOO_SLOW,
    "large": "The result of the check is larger than 1 MiB. Use columns with shorter values.",
    "failed": "The database refused the check. Verify that its account can read the tables, and that the compared columns have matching types. Nothing was changed.",
    "unreadable": "The database client stopped or returned an unreadable result.",
}

_used: dict[str, float] = {}
_used_lock = threading.Lock()


def _load(name):
    """A module of the API's data check package, loaded by path. Those modules use the standard library only."""
    package = "dia_data_checks"
    if package not in sys.modules:
        spec = importlib.util.spec_from_file_location(package, _PACKAGE / "__init__.py",
                                                      submodule_search_locations=[str(_PACKAGE)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        spec.loader.exec_module(module)
    return importlib.import_module(package + "." + name)


model, repairs, sql, fit, receipts = _load("model"), _load("repair"), _load("sql"), _load("fit"), _load("receipts")


def use_once(claims):
    """Refuse a token that was used before. An id is kept until its token has expired."""
    now, expires = time.time(), claims["exp"]
    if expires > now + TOKEN_SECONDS + 5:
        raise SchemaError("Data check authorization is valid for too long.", 403)
    with _used_lock:
        for token_id in [key for key, until in _used.items() if until < now]:
            del _used[token_id]
        if claims["jti"] in _used:
            raise SchemaError("This data check authorization was already used. Start the check again.", 403)
        _used[claims["jti"]] = expires + 5


def requested_check(body, claims):
    """The check, if it is the exact definition the token was issued for."""
    try:
        check = model.parse_check(body.get("check"))
    except (model.CheckError, RecursionError):
        raise SchemaError("The check is not valid. Reload it and try again.", 400) from None
    require_digest(claims, "check_sha256", check.digest())
    return check


def requested_preview(body, claims):
    """The check and the repair rule, if both are exactly what the token was issued for."""
    try:
        check = model.parse_check(body.get("check"))
        repair = repairs.parse_repair(body.get("repair"), check)
    except repairs.RepairError as exc:
        raise SchemaError(str(exc), 400) from None
    except (model.CheckError, RecursionError):
        raise SchemaError("The check is not valid. Reload it and try again.", 400) from None
    require_digest(claims, "repair_sha256", repair.digest(check))
    return check, repair


def require_digest(claims, name, digest):
    allowed = claims.get(name)
    if not isinstance(allowed, str) or not hmac.compare_digest(allowed.encode(), digest.encode()):
        raise SchemaError("Data check authorization does not match this check. Reload it and try again.", 403)


def handle(operation, body, token, origin, helper):
    if operation not in _FIELDS or not set(body) <= _FIELDS[operation]:
        raise SchemaError("Invalid data check request.", 400)
    claims = runtime.authorize(operation, body, token, origin, helper, prefix=PREFIX, feature="Data check")
    check = repair = None
    if operation == "check":
        check = requested_check(body, claims)
    elif operation == "preview":
        check, repair = requested_preview(body, claims)
    use_once(claims)
    source, database = body["source"], body.get("database")
    if check and not database:
        raise SchemaError("Choose a database before running the check.", 400)
    budget = runtime.Budget(timeout=TOTAL_SECONDS, max_bytes=MAX_OUTPUT, messages=_MESSAGES) if check else runtime.Budget()
    try:
        with tempfile.TemporaryDirectory(prefix="data-check-ssh-") as directory:
            docker = runtime.connect(source, helper, budget, directory)
            engine, configured = catalog.detect_engine(runtime.inspect_source(docker, source))
            client = catalog.Client(docker, source["container_id"], engine)
            discovery = catalog.discover(client, engine, configured, database)
            if repair:
                answer, signed = run_preview(check, repair, client, discovery, database)
            elif check:
                answer, signed = run_check(check, client, discovery, database)
            else:
                answer, signed = describe(client, source, discovery, database, body.get("schemas") or [])
            runtime.inspect_source(docker, source)     # a result from a container that changed is not returned
            budget.remaining()
    except SchemaError as exc:
        if check and exc.status == 408:
            return {"status": "timed_out", "detail": _TOO_SLOW}
        raise
    if signed is not None:
        provenance = {key: source[key] for key in ("project_id", "environment", "host_id", "container_id", "image_id")}
        provenance.update(engine=discovery["engine"], engine_version=discovery["version"], database=database,
                          ran_at=datetime.now(timezone.utc).isoformat())
        if repair:
            provenance["repair_sha256"] = repair.digest(check)
        elif check:
            provenance["check_sha256"] = check.digest()
        answer["result"] = sign(operation, signed, provenance, claims, helper)
    return answer


def sign(operation, summary, provenance, claims, helper):
    envelope = {"operation": operation, "summary": summary, "provenance": provenance, "sub": claims["sub"],
                "origin": claims["origin"], "expires_at": int(time.time()) + receipts.lifetime(operation)}
    return {**envelope, "receipt": receipts.sign(envelope, helper.shared_secret().decode())}


# --- describe ------------------------------------------------------------------------------------------------------

def describe(client, source, discovery, database, schemas):
    """The live catalog of the chosen schemas, or only the choices when no database is chosen. Reads no rows."""
    choices = {key: discovery[key] for key in ("engine", "version", "databases", "configured_database", "schemas",
                                               "configured_schemas")}
    if not database:
        return {"status": "ok", **choices}, None
    schemas = schemas or discovery["configured_schemas"] or discovery["schemas"]     # not every database has "public"
    if not schemas or not set(schemas) <= set(discovery["schemas"]):
        raise SchemaError("Choose existing non-system schemas from the discovered database.")
    engine = discovery["engine"]
    rows = catalog.read_catalog(client, engine, database, schemas)
    schema, warnings = catalog.normalize(rows, source, engine, database)
    facts = table_facts(rows, catalog.read_enums(client, engine, database, schemas))
    return {"status": "ok", **choices}, {"schema": schema, "facts": facts, "warnings": warnings}


def table_facts(rows, enums):
    """What a check needs and the normalized schema keeps only as text, per table."""
    facts = {}
    for row in rows:
        if row.get("kind") == "table":
            facts[row["namespace"], row["table"]] = {
                "namespace": row["namespace"], "table": row["table"],
                "base_table": row.get("relation_kind") in ("r", "p", "BASE TABLE"),
                "partition": bool(row.get("partition")),
                "enums": {}, "checks": [], "foreign_keys": []}
    parts = {}
    for row in rows:
        fact = facts.get((row.get("namespace"), row.get("table")))
        if fact is None:
            continue
        if row.get("kind") == "constraint" and row.get("constraint_type") == "c":
            fact["checks"].append(row["definition"])
        elif row.get("kind") == "constraint" and row.get("constraint_type") == "f":
            # All of them: the normalized schema leaves out one that is deferrable or points outside the chosen schemas.
            fact["foreign_keys"].append({**{key: row.get(key) for key in _FOREIGN_KEY}, "validated": row.get("validated") is not False})
        elif row.get("kind") == "fk_part":
            parts.setdefault((row["namespace"], row["table"], row["name"]), []).append(row)
        elif row.get("kind") == "metadata" and str(row["definition"]).startswith("CREATE TABLE"):
            fact["checks"] += [line.strip().rstrip(",") for line in row["definition"].splitlines() if " CHECK (" in line]
    for (namespace, table, name), rows_of_key in parts.items():
        rows_of_key.sort(key=lambda row: row["ordinal"])
        facts[namespace, table]["foreign_keys"].append({
            "name": name, "columns": [row["column"] for row in rows_of_key],
            "target_namespace": rows_of_key[0]["target_namespace"], "target_table": rows_of_key[0]["target_table"],
            "target_columns": [row["target_column"] for row in rows_of_key], "validated": True})
    for row in enums:
        if (row["namespace"], row["table"]) in facts:
            facts[row["namespace"], row["table"]]["enums"][row["column"]] = row["values"]
    return list(facts.values())


# --- check ---------------------------------------------------------------------------------------------------------

def in_live_tables(check, client, discovery, database, extra=()):
    """The check for this database with its live tables, or what they lack. ``extra`` are more columns of the checked table."""
    engine = discovery["engine"]
    dialect = sql.dialect_for(engine)
    if check.table[0] is None:
        if not dialect.namespace_is_database:
            raise SchemaError("This check does not say which schema its table is in. Edit it and choose one.")
        check = check.in_database(database)            # the one the token names
    references = check.references()
    # Outside these schemas are system tables, or another database than the one the token names.
    outside = sorted({namespace for namespace, _ in references} - set(discovery["schemas"]))
    if outside:
        return check, {}, mismatch([{"namespace": namespace} for namespace in outside])
    references[check.table] = list(dict.fromkeys([*references[check.table], *extra]))
    live = catalog.read_tables(client, engine, database, sorted(references))
    missing = missing_parts(references, live)
    if not missing:
        for name, columns in references.items():
            if live[name].get("hidden"):
                raise SchemaError(f"Row security hides rows of {name[1]} from the database account of the helper, so the result would be "
                                  "wrong. Use an account that sees all rows.")
            foreign = [column for column in columns if column in live[name].get("extension", [])]
            if foreign:
                raise SchemaError(f"The type of {name[1]}.{foreign[0]} comes from an extension with its own way to compare values, "
                                  "such as citext. Checks use the built-in one only, so the result could be wrong. Leave this column out.")
    return check, live, mismatch(missing) if missing else None


def run_check(check, client, discovery, database):
    """The answer with its sample rows, and the summary to sign. No summary means that the check did not run."""
    engine = discovery["engine"]
    dialect = sql.dialect_for(engine)
    check, live, problem = in_live_tables(check, client, discovery, database)
    if problem:
        return problem, None
    refuse_unreliable(check, live, dialect)
    table = live[check.table]
    time_column = check.parameters["time_column"]
    if time_column and not dialect.is_moment(table["columns"][time_column]):
        raise SchemaError("The time column of this check does not hold a date or time. Choose another column.")
    try:
        statements = [sql.render_summary(check, engine), sql.render_samples(check, engine, table["primary_key"], table["columns"])]
    except sql.RenderError as exc:
        raise SchemaError(str(exc)) from None
    rows = read(statements, "summary", client, dialect, database)
    if rows is None:
        return {"status": "timed_out", "detail": _TOO_SLOW}, None
    summary = {key: value for key, value in rows[0].items()
               if key not in ("earliest", "latest") or (value is not None and _MOMENT.fullmatch(value))}
    return {"status": "ok", "samples": [{"key": row["key"], "values": row["values"]} for row in rows[1:]]}, summary


def read(statements, first, client, dialect, database):
    """The rows of a limited run: one of the kind ``first``, then samples. None when the server stopped it."""
    try:
        rows = client.query(";\n".join([*dialect.limits(STATEMENT_MS, LOCK_MS), *statements]) + ";", database)
    except runtime.CommandFailed as exc:
        if dialect.stopped_by_limit(exc.diagnostics):
            return None
        raise SchemaError(str(exc)) from None          # without the diagnostics, which can quote a value
    if not rows or rows[0].get("kind") != first or any(row.get("kind") != "sample" for row in rows[1:]):
        raise SchemaError(_MESSAGES["unreadable"])
    return rows


# --- preview -------------------------------------------------------------------------------------------------------

def run_preview(check, repair, client, discovery, database):
    """What a repair would change, without writing. The rows with old and new values are not part of what is signed."""
    engine = discovery["engine"]
    dialect = sql.dialect_for(engine)
    check, live, problem = in_live_tables(check, client, discovery, database, [repair.source] if repair.source else [])
    if problem:
        return problem, None
    table = live[check.table]
    refuse_unreliable(check, live, dialect)
    facts = catalog.read_update_facts(client, engine, database, check.table)
    types = {name: found["columns"] for name, found in live.items()}
    try:
        repairs.refuse_unsafe(repair, {**facts, "primary_key": table["primary_key"]})
        fit.refuse_types(check, repair, types, dialect, domains=facts["domains"], enums=facts["enums"], primary_key=table["primary_key"])
        copied = [name for name in {repair.column, *table["primary_key"], *facts["on_update"]} if dialect.has_zone(table["columns"][name])]
        zone = time_zone(fit.needs_zone(check, repair, types, dialect), bool(copied), dialect, facts["time_zone"])
        statements = sql.render_preview(check, repair, engine, table["primary_key"], table["columns"])
    except (repairs.RepairError, sql.RenderError) as exc:
        raise SchemaError(str(exc)) from None
    # In the zone in which the files will run.
    rows = read([*([dialect.set_zone(zone)] if zone else []), *statements], "preview", client, dialect, database)
    if rows is None:
        return {"status": "timed_out", "detail": _TOO_SLOW}, None
    # The types are signed, because the package creates a table with the same ones.
    described = lambda name: {"name": name, "type": facts["types"][name], "collation": facts["collations"].get(name)}
    # A calculated column can change with the repaired one, so a foreign key to either would matter.
    followed = {repair.column, *facts["calculated"]} & set(facts["indexed"])
    summary = {**rows[0], "time_zone": zone,
               "on_update": [name for name in facts["on_update"] if name != repair.column],
               "references_known": facts["references_known"] or not followed, "key": [described(name) for name in table["primary_key"]], "column": described(repair.column)}
    return {"status": "ok", "samples": [{key: row[key] for key in ("key", "old", "new")} for row in rows[1:]],
            "update": {key: facts[key] for key in ("triggers", "triggers_known")}}, summary


def refuse_unreliable(check, live, dialect):
    try:
        fit.refuse_unreliable(check, {name: found["columns"] for name, found in live.items()}, dialect)
    except fit.TypeRefused as exc:
        raise SchemaError(str(exc)) from None


def time_zone(matters, copied, dialect, session):
    """The time zone that the files need: the one of this session if the result depends on it. MySQL and MariaDB also copy a
    point in time through the zone of the session, which loses an hour where the clock is set back, so there it is a fixed one."""
    through_zone = copied and dialect.namespace_is_database
    if not matters:
        return "UTC" if through_zone else None
    if session == "SYSTEM":
        raise SchemaError("This repair depends on the time zone, and the database server uses the one of its operating system, whose name "
                          "is not reliable. Start the server with a default time zone, such as --default-time-zone=+03:30.")
    if not isinstance(session, str) or not _ZONE.fullmatch(session):
        raise SchemaError("The time zone of the database session has an unusual name, and this repair depends on it.")
    if through_zone and session not in sql.UTC and not sql.FIXED_ZONE.fullmatch(session):
        raise SchemaError(f"This repair depends on the time zone {session}, where the clock is set back once a year. {dialect.name} cannot "
                          "copy a timestamp of that hour without changing it, so there is no repair. The check still finds the rows.")
    return session


def missing_parts(references, live):
    missing = []
    for (namespace, table), columns in references.items():
        found = live.get((namespace, table))
        if found is None or not found["base"]:
            missing.append({"namespace": namespace, "table": table})
        else:
            missing += [{"namespace": namespace, "table": table, "column": name}
                        for name in columns if name not in found["columns"]]
    return missing


def mismatch(missing):
    names = ", ".join(".".join(part.values()) for part in missing[:5])
    return {"status": "schema_mismatch", "missing": missing,
            "detail": f"This database does not have what the check names: {names}. Nothing was run."}
