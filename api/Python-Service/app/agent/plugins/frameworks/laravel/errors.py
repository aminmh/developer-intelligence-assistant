"""Laravel error semantics from PHP facts.

Answers "what can throw here?", "are custom exceptions used?":
  * custom_exceptions — app/Exceptions/**/*.php classes (custom error types)
                        and whether they override render()/report()
  * throw_hotspots    — per-file counts of ``throw new X`` in app code (top N)
  * catch_hotspots    — per-file counts of catch clauses (top N)
  * handler_configured — bootstrap/app.php ``->withExceptions(...)`` or a
                        legacy app/Exceptions/Handler.php

Reads the ``php-facts-4`` export only (``throws``/``catches`` per file; spec:
language-fact-producers, rule 1). Honest absence: a project with no
app/Exceptions and no throws reports empty lists.

``extract_errors(facts)`` returns ``{"custom_exceptions": [{name, file, extends,
renders, reports}], "throw_hotspots": [{file, throws}], "catch_hotspots":
[{file, catches}], "handler_configured": bool}``.
"""

from __future__ import annotations

from typing import Any

from agent.core.facts import PhpFacts, short_name

EXCEPTIONS_DIR = "app/Exceptions/"
LEGACY_HANDLER = "app/Exceptions/Handler.php"
_MAX_HOTSPOTS = 8


def _with_exceptions(facts: PhpFacts) -> bool:
    from agent.plugins.frameworks.laravel.knowledge import lists

    for path in lists().values("bootstrap_files"):
        for call, _file in facts.calls(path):
            if call.get("name") == "withExceptions" or any(s.get("name") == "withExceptions" for s in call.get("chain") or []):
                return True
    return False


def extract_errors(facts: PhpFacts) -> dict[str, Any]:
    """Aggregate custom-exception and throw/catch facts of one framework root."""
    files = sorted(facts.files(), key=lambda f: str(f.get("path") or ""))
    exceptions: list[dict[str, Any]] = []
    for file in files:
        rel = str(file.get("path") or "")
        if not rel.startswith(EXCEPTIONS_DIR) or not rel.endswith(".php"):
            continue
        cls = next((c for c in file.get("classes") or [] if not c.get("anonymous")), None)
        methods = {m.get("name") for m in (cls or {}).get("methods") or []}
        parents = (cls or {}).get("extends") or []
        exceptions.append({
            "name": cls["name"] if cls else rel.rsplit("/", 1)[-1][:-4],
            "file": rel,
            "extends": short_name(parents[0]) if parents else None,
            "renders": "render" in methods,
            "reports": "report" in methods,
        })

    throw_hotspots: list[dict[str, Any]] = []
    catch_hotspots: list[dict[str, Any]] = []
    for file in files:
        rel = str(file.get("path") or "")
        if not rel.startswith("app/") or rel.endswith(".blade.php"):
            continue
        throws = sum(1 for t in file.get("throws") or [] if t.get("class"))  # `throw new X`, not rethrows
        catches = len(file.get("catches") or [])
        if throws:
            throw_hotspots.append({"file": rel, "throws": throws})
        if catches:
            catch_hotspots.append({"file": rel, "catches": catches})
    throw_hotspots.sort(key=lambda h: h["throws"], reverse=True)
    catch_hotspots.sort(key=lambda h: h["catches"], reverse=True)

    return {
        "custom_exceptions": exceptions,
        "throw_hotspots": throw_hotspots[:_MAX_HOTSPOTS],
        "catch_hotspots": catch_hotspots[:_MAX_HOTSPOTS],
        "handler_configured": _with_exceptions(facts) or facts.file(LEGACY_HANDLER) is not None,
    }
