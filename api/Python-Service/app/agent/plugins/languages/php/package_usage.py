"""PHP ``package_usage``: project methods and classes that use an installed Composer package.

Packages and their namespaces come from ``composer.lock`` (@api/Python-Service/app/agent/plugins/languages/php/packages.py);
uses come from PHP facts, whose class names are fully resolved: ``new`` and static calls, namespaced
function calls, and ``extends``/``implements``. A call through a variable of unknown class is not seen,
so the result is a lower bound. Contract: @.archcore/regression/upgrade-baseline.spec.md clauses 16-17.
"""

from __future__ import annotations

from typing import Any

from agent.core.records import PackageUsageRecord
from agent.core.revision import RevisionContext


def _owner(name: str | None, prefixes: list[tuple[str, str]]) -> str | None:
    """The package whose longest namespace prefix names ``name``."""
    fqn = (name or "").lstrip("\\")
    for prefix, package in prefixes:  # longest first
        if fqn.startswith(prefix):
            return package
    return None


def usage_from_facts(facts: Any, packages: list[Any]) -> list[PackageUsageRecord]:
    prefixes = sorted(((ns, p.name) for p in packages for ns in p.namespaces), key=lambda item: -len(item[0]))
    if not prefixes:
        return []
    seen: set[tuple[str, str, str, str]] = set()
    out: list[PackageUsageRecord] = []

    def add(package: str | None, symbol: str | None, file: str, line: Any, kind: str, target: str) -> None:
        if not package or not symbol:
            return
        key = (package, symbol, kind, target)
        if key not in seen:
            seen.add(key)
            out.append(PackageUsageRecord(package=package, symbol=symbol, file=file,
                                          line=line if isinstance(line, int) else None, kind=kind, target=target))

    for call, file in facts.calls():
        kind = call.get("kind")
        target = call.get("class") if kind in ("new", "static") else call.get("name") if kind == "function" else None
        if isinstance(target, str):
            add(_owner(target, prefixes), call.get("scope"), file.get("path", ""), call.get("line"), kind, target.lstrip("\\"))
    for cls, file in facts.classes():
        for kind in ("extends", "implements"):
            for parent in cls.get(kind) or []:
                add(_owner(parent, prefixes), cls.get("fqn"), file.get("path", ""), cls.get("line"), kind,
                    str(parent).lstrip("\\"))
    return out


def provide_package_usage(context: RevisionContext) -> list[PackageUsageRecord]:
    from agent.interfaces.capabilities import CapabilityUnavailable
    from agent.plugins.languages.php.packages import provide_installed_packages

    packages = provide_installed_packages(context)
    if not packages:
        return []
    facts = context.facts("php")
    if facts is None:
        raise CapabilityUnavailable("PHP facts are unavailable for this revision, so package usage is unknown.")
    return usage_from_facts(facts, packages)
