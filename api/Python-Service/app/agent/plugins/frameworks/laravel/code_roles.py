"""Laravel ``code_roles``: test directories and the migrations directory.

Read from ``composer.json`` and PHPUnit configuration as data; ``database/migrations`` is Laravel's
fixed location. Decision: @.archcore/regression/regression-verdicts-cover-production-code-only.adr.md.
"""

from __future__ import annotations

from agent.core.records import CodeRoleRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.composer_roles import composer_test_roles

MIGRATIONS_DIR = "database/migrations/"


def provide_code_roles(context: RevisionContext) -> list[CodeRoleRecord]:
    records = composer_test_roles(context, "laravel")
    files = context.archive_files or frozenset(context.files)
    if any(path.startswith(MIGRATIONS_DIR) for path in files):
        records.append(CodeRoleRecord(framework="laravel", role="migration", pattern=MIGRATIONS_DIR,
                                      source="Laravel convention"))
    return records
