"""The root ``package.json`` for the Express, NestJS and Next.js plugins; installed versions come from the
typescript plugin's lockfile reader (@api/Python-Service/app/agent/plugins/languages/typescript/packages.py).
"""

from __future__ import annotations

import json

from agent.core.records import PackageRecord
from agent.core.revision import RevisionContext

ECOSYSTEM = "npm"


def manifest(context: RevisionContext) -> dict:
    try:
        data = json.loads(context.read_text("package.json") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def dependencies(context: RevisionContext) -> dict[str, bool]:
    """Direct dependency name → True when dev-only, from the root ``package.json``."""
    data = manifest(context)
    found: dict[str, bool] = {}
    for section, dev in (("devDependencies", True), ("peerDependencies", False), ("optionalDependencies", False),
                         ("dependencies", False)):
        for name in (data.get(section) or {}) if isinstance(data.get(section), dict) else {}:
            found[name] = dev and found.get(name, True)
    return found


def provide_installed_packages(context: RevisionContext) -> list[PackageRecord]:
    """The typescript plugin's lockfile reader, so installed versions have one source."""
    from agent.plugins.languages.typescript.packages import provide_installed_packages as provide

    return provide(context)
