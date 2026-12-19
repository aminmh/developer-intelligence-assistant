"""Symfony ``run_hints``: what a developer needs to start a Symfony revision locally.

Read from configuration files as data; nothing here runs a command
(@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).
"""

from __future__ import annotations

import json

from agent.core.records import RunHintRecord
from agent.core.revision import RevisionContext

# Variables a Symfony app cannot boot or serve requests without; Symfony commits .env and keeps secrets in .env.local.
_REQUIRED_ENV = ("APP_ENV", "APP_SECRET", "DATABASE_URL")


def _hint(kind: str, name: str, detail: str, file: str = "", line: int | None = None) -> RunHintRecord:
    return RunHintRecord(framework="symfony", kind=kind, name=name, detail=detail, file=file, line=line)


def _packages(context: RevisionContext) -> set[str]:
    try:
        data = json.loads(context.read_text("composer.json") or "{}")
    except ValueError:
        return set()
    return {*(data.get("require") or {}), *(data.get("require-dev") or {})} if isinstance(data, dict) else set()


def provide_run_hints(context: RevisionContext) -> list[RunHintRecord]:
    hints: list[RunHintRecord] = []
    if context.exists("composer.json"):
        hints.append(_hint("command", "composer install", "Install PHP dependencies.", "composer.json"))
    packages = _packages(context)
    # .env itself is never read (it can hold secrets); an example file lists the keys, else the usual ones are named.
    example = next((name for name in (".env.dist", ".env.example") if context.exists(name)), None)
    if example:
        for number, raw in enumerate((context.read_text(example) or "").splitlines(), start=1):
            key = raw.split("=", 1)[0].strip()
            if key in _REQUIRED_ENV:
                hints.append(_hint("env", key, "Set this variable in .env.local (Symfony reads it after .env).",
                                   example, number))
    else:
        for key in _REQUIRED_ENV:
            if key != "DATABASE_URL" or {"doctrine/orm", "symfony/orm-pack"} & packages:
                hints.append(_hint("env", key, "Set this variable in .env.local (Symfony reads it after .env).", ".env"))
    if any(path.startswith("migrations/") and path.endswith(".php") for path in context.files):
        hints.append(_hint("command", "php bin/console doctrine:migrations:migrate --no-interaction",
                           "Create the schema.", "migrations"))
    elif "doctrine/orm" in packages or "symfony/orm-pack" in packages:
        hints.append(_hint("command", "php bin/console doctrine:schema:create",
                           "Create the schema (the project has no migrations).", "composer.json"))
    if any(path.startswith("src/DataFixtures/") for path in context.files):
        hints.append(_hint("command", "php bin/console doctrine:fixtures:load --no-interaction",
                           "Load the fixtures. Use the same data for base and candidate so responses compare.",
                           "src/DataFixtures"))
    hints.append(_hint("command", "php -S 127.0.0.1:8000 -t public",
                       "Start the app (or `symfony server:start --port=8000`).", "public/index.php"))
    hints.append(_hint("port", "8000", "The commands above serve on port 8000.", "public/index.php"))
    return hints
