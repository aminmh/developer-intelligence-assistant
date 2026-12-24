"""Data checks work for a project in any language, so their code names no language, framework or data library.

Knowledge of one belongs in a plugin (.archcore/data-repair/data-checks-and-repair.spec.md, clause 1).
"""
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent
CORE = sorted((APP / "data_checks").rglob("*.py"))
HELPER = APP.parent.parent / "telemetry-dev" / "runtime_data_checks.py"

LIBRARIES = {
    "eloquent", "doctrine", "django", "sqlalchemy", "sqlmodel", "alembic", "prisma", "typeorm", "drizzle", "sequelize",
    "knex", "mikroorm", "gorm", "hibernate", "jpa", "flyway", "liquibase", "activerecord", "active record", "dapper",
    "entity framework", "phinx", "propel", "peewee", "tortoise",
}
OTHERS = {"rails", "spring boot", "ruby", "java", "kotlin", "golang", "rust", "csharp", "node.js", "composer", "artisan"}


def plugin_names() -> set[str]:
    """Every language and framework DIA has a plugin for, so a new plugin is covered without a change here."""
    folders = [folder for kind in ("languages", "frameworks") for folder in (APP / "agent" / "plugins" / kind).iterdir()]
    # "go" is an everyday word ("golang" is listed above), and "frontend" is not a framework.
    return {folder.name for folder in folders if (folder / "__init__.py").exists()} - {"go", "frontend"}


def names_in(text: str) -> set[str]:
    # Two names that are about DIA itself, not about a project: a folder of this repository, and its own web framework.
    text = re.sub(r"(?m)^from fastapi import .*$", "", text.replace("Python-Service", ""))
    banned = LIBRARIES | OTHERS | plugin_names()
    pattern = r"(?<![a-z])(" + "|".join(sorted(map(re.escape, banned), key=len, reverse=True)) + r")(?![a-z])"
    return set(re.findall(pattern, text.lower()))


def test_the_scan_finds_a_name():
    assert {"laravel", "php"} <= plugin_names()
    assert names_in("if framework == 'laravel': use_php_casts()") == {"laravel", "php"}
    assert names_in("from fastapi import Path\nan expression in Python-Service") == set()
    assert names_in("from fastapi import Path\nif framework == 'fastapi': ...") == {"fastapi"}


def test_the_core_names_no_language_framework_or_data_library():
    assert {"model.py", "sql.py", "store.py", "http.py"} <= {path.name for path in CORE}
    assert {path.name: names for path in CORE if (names := names_in(path.read_text()))} == {}


def test_the_helper_names_no_language_framework_or_data_library():
    if not HELPER.exists():
        pytest.skip("The helper's data check module is not in this checkout or container.")
    assert names_in(HELPER.read_text()) == set()
