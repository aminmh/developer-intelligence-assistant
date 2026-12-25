"""Checks suggested from the live catalog alone, so they work for a database without any indexed source.

The input is what the helper's ``describe`` operation returns: the normalized schema and the facts per table. Every
suggestion is a guess, from structure or from names. A developer confirms it before it runs
(.archcore/data-repair/data-checks-and-repair.spec.md, clauses 4, 8 and 14).

A rule stays quiet when it is not sure. A wrong guess costs the developer's trust, while a missing one can still be
added by hand.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Iterator

from data_checks.model import CheckError, parse_check
from data_checks.sql import RenderError, dialect_for, render_summary

# Words that begin and end a period, in the same form.
_PERIODS = (("start", "end"), ("starts", "ends"), ("started", "ended"), ("starting", "ending"), ("start", "finish"),
            ("started", "finished"), ("start", "stop"), ("started", "stopped"), ("begin", "end"), ("begins", "ends"),
            ("began", "ended"), ("from", "to"), ("from", "until"), ("from", "till"))
_IRREGULAR = {"people": "person", "children": "child", "men": "man", "women": "woman", "indices": "index",
              "vertices": "vertex", "matrices": "matrix", "criteria": "criterion", "media": "medium"}
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[^\WA-Z\d_]+|\d+")

Name = tuple[str, str]


def suggest(schema: dict[str, Any], facts: list[dict[str, Any]], engine: str) -> list[dict[str, Any]]:
    """Suggested checks in a stable order. Each has a valid ``definition`` and says what it was guessed from."""
    tables = _tables(schema, facts)
    portable = dialect_for(engine).namespace_is_database
    found: dict[str, dict[str, Any]] = {}
    for definition, basis, reason in (*_not_validated(tables), *_named_after(tables), *_periods(tables, engine)):
        try:
            check = parse_check(_without_namespace(definition) if portable else definition)
            render_summary(check.in_database(definition["namespace"]), engine)
        except (CheckError, RenderError):
            continue                        # for example a name that the renderer refuses: such a check could never run
        found.setdefault(check.digest(), {"definition": check.definition, "digest": check.digest(), "origin": "database",
                                          "guessed_from": basis, "reason": reason})
    return list(found.values())


def _tables(schema: dict[str, Any], facts: list[dict[str, Any]]) -> dict[Name, dict[str, Any]]:
    """The base tables. A partition is left out, because its parent has the same rows."""
    known = {(fact["namespace"], fact["table"]): fact for fact in facts}
    tables = {}
    for table in schema["tables"]:
        name = (table["namespace"], table["name"])
        fact = known.get(name)
        if fact is None or not fact["base_table"] or fact["partition"]:
            continue
        names = {column["id"]: column["name"] for column in table["columns"]}
        tables[name] = {
            "columns": {column["name"]: column["type"] for column in table["columns"]},
            "keys": [[names[item] for item in key["column_ids"]]
                     for key in sorted(table["keys"], key=lambda key: key["kind"] != "primary")],
            "foreign_keys": fact["foreign_keys"], "checks": fact["checks"],
        }
    return dict(sorted(tables.items()))


def _without_namespace(definition: dict[str, Any]) -> dict[str, Any]:
    """The same check for a database of any name, so that it also runs in another environment."""
    parameters = {key: value for key, value in definition.get("parameters", {}).items() if key != "target_namespace"}
    return {**definition, "namespace": None, "parameters": parameters}


def _orphan(name: Name, columns: list[str], target: Name, target_columns: list[str]) -> dict[str, Any]:
    return {"kind": "orphan", "namespace": name[0], "table": name[1], "columns": columns,
            "parameters": {"target_namespace": target[0], "target_table": target[1], "target_columns": target_columns}}


# --- structure -----------------------------------------------------------------------------------------------------

def _not_validated(tables: dict[Name, dict[str, Any]]) -> Iterator[tuple[dict[str, Any], str, str]]:
    """A foreign key that guards new rows only: the database never looked at the rows that were there before it."""
    for name, table in tables.items():
        for key in table["foreign_keys"]:
            target = (key["target_namespace"], key["target_table"])
            if not key["validated"] and target in tables:
                yield (_orphan(name, key["columns"], target, key["target_columns"]), "structure",
                       f"The foreign key {key['name']} was never validated, so older rows can point to a missing {target[1]} row.")


# --- names ---------------------------------------------------------------------------------------------------------

def _named_after(tables: dict[Name, dict[str, Any]]) -> Iterator[tuple[dict[str, Any], str, str]]:
    """A column named after another table and its key, such as customer_id for customers.id."""
    prefix = _shared_prefix(tables)
    targets: dict[tuple[str, ...], list[tuple[Name, str]]] = defaultdict(list)
    for name, table in tables.items():
        for column in dict.fromkeys(key[0] for key in table["keys"] if len(key) == 1):
            for words in _reference_names(_words(name[1])[prefix:], _words(column)):
                targets[words].append((name, column))
    for name, table in tables.items():
        referencing = {column for key in table["foreign_keys"] for column in key["columns"]}
        for column, kind in table["columns"].items():
            words = _words(column)
            if column in referencing or (*words[:-1], "type") in {tuple(_words(other)) for other in table["columns"]}:
                continue            # the database knows this reference, or the row says which table it points to
            matches = targets.get(tuple(words), [])
            if any(target == name for target, _ in matches):
                continue            # the table's own key, or a reference to itself that the name does not prove
            matches = [match for match in matches if match[0][0] == name[0]] or matches
            if len({target for target, _ in matches}) != 1:
                continue
            target, key = matches[0]
            if _base_type(kind) == _base_type(tables[target]["columns"][key]):
                yield (_orphan(name, [column], target, [key]), "names",
                       f"{column} is named after {target[1]}.{key} and has the same type, but no foreign key protects it.")


def _reference_names(table: list[str], key: list[str]) -> set[tuple[str, ...]]:
    """What a column that points to this key can be called."""
    if not table or not key:
        return set()
    names = set()
    for last in _singulars(table[-1]):
        own = (*table[:-1], last)
        # customers.customer_id is referenced under its own name, customers.id as customer_id.
        names.add(tuple(key) if tuple(key[:len(own)]) == own and len(key) > len(own) else (*own, *key))
    return names


def _shared_prefix(tables: dict[Name, dict[str, Any]]) -> int:
    """1 when every table starts with the same word, as in wp_posts and wp_comments. That word is not part of the name."""
    words = [_words(table) for _, table in tables]
    return int(len(words) > 2 and all(len(item) > 1 for item in words) and len({item[0] for item in words}) == 1)


def _singulars(word: str) -> set[str]:
    """The word and what it could be the plural of. Only a form that a column really uses ever matches."""
    forms = {word, _IRREGULAR.get(word, word)}
    if word.endswith("s") and not word.endswith("ss"):
        forms.add(word[:-1])
        if word.endswith("ies"):
            forms.add(word[:-3] + "y")
        elif word.endswith("ses"):
            forms |= {word[:-2], word[:-2] + "is"}
        elif word.endswith(("xes", "ches", "shes", "zes", "oes")):
            forms.add(word[:-2])
        elif word.endswith("ves"):
            forms |= {word[:-3] + "f", word[:-3] + "fe"}
    return forms


# --- periods -------------------------------------------------------------------------------------------------------

def _periods(tables: dict[Name, dict[str, Any]], engine: str) -> Iterator[tuple[dict[str, Any], str, str]]:
    """Two dates or times whose names differ only in the word for start and end."""
    dialect = dialect_for(engine)
    for name, table in tables.items():
        # Not a time of day: a night shift starts at 22:00 and ends at 06:00.
        moments = {tuple(_words(column)): column for column, kind in table["columns"].items() if dialect.is_moment(kind)}
        for words, start in moments.items():
            for first, last in _PERIODS:
                if words.count(first) != 1:
                    continue
                end = moments.get(tuple(last if word == first else word for word in words))
                if end is None or _base_type(table["columns"][start]) != _base_type(table["columns"][end]):
                    continue
                if any(_mentions(text, start) and _mentions(text, end) for text in table["checks"]):
                    continue        # a constraint of the database already compares them
                yield ({"kind": "order", "namespace": name[0], "table": name[1], "columns": [start, end]}, "names",
                       f"{start} and {end} look like the start and the end of one period.")


def _mentions(text: str, column: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(column) + r"(?!\w)", text, re.IGNORECASE) is not None


# --- small parts ---------------------------------------------------------------------------------------------------

def _words(name: str) -> list[str]:
    """customer_id, customerId and CustomerID all give customer and id."""
    return [word.lower() for word in _WORD.findall(name)]


def _base_type(kind: str) -> str:
    """The type without its length, display width, sign, character set or collation: those do not change what matches."""
    return re.sub(r"\([^)]*\)|\b(unsigned|zerofill)\b|\b(character set|collate)\b.*", "", kind.lower()).strip()
