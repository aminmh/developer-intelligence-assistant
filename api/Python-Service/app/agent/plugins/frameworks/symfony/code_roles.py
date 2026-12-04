"""Symfony ``code_roles``: test directories and Doctrine migration directories.

Read from ``composer.json``, PHPUnit configuration and ``config/packages/doctrine_migrations.yaml``
as data. Decision: @.archcore/regression/regression-verdicts-cover-production-code-only.adr.md.
"""

from __future__ import annotations

import re

from agent.core.records import CodeRoleRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.composer_roles import composer_test_roles, directory_pattern

MIGRATIONS_CONFIG = ("config/packages/doctrine_migrations.yaml", "config/packages/doctrine_migrations.yml")
_PROJECT_DIR = re.compile(r"%kernel\.project_dir%/([^'\"\s]+)")
_DEFAULT_DIR = "migrations/"


def provide_code_roles(context: RevisionContext) -> list[CodeRoleRecord]:
    records = composer_test_roles(context, "symfony")
    found = False
    for name in MIGRATIONS_CONFIG:
        text = context.read_text(name)
        if not text:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            for match in _PROJECT_DIR.finditer(line):
                pattern = directory_pattern(match.group(1))
                if pattern:
                    found = True
                    records.append(CodeRoleRecord(framework="symfony", role="migration", pattern=pattern,
                                                  source=name, line=number))
    files = context.archive_files or frozenset(context.files)
    if not found and any(path.startswith(_DEFAULT_DIR) for path in files):
        # DoctrineMigrationsBundle's recipe default when the configuration does not say.
        records.append(CodeRoleRecord(framework="symfony", role="migration", pattern=_DEFAULT_DIR,
                                      source="DoctrineMigrationsBundle default"))
    return records
