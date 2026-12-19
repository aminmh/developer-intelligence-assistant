"""Framework fixtures: one scenario per framework, its expected records, checked at every committed major line.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rules 15-16).

Layout (``tests/fixtures/frameworks/<framework>/``):

- ``scenario/``: files copied over the official skeleton by ``scripts/framework-fixtures.py``.
- ``<major>/``: the skeleton at one release of that major line plus the scenario; ``fixture.json``
  names the exact version and the skeleton source. Built, never edited by hand.
- ``expected/<capability>.json``: the normalized records every line must give, in any order.

A plugin that provides capability records is checked per advertised capability. The front-end plugins
provide none; their ``analyze()`` UI map (routes, components and HTTP calls) is checked as
``expected/ui_map.json``.

Write the expected records with ``just framework-fixtures-expected <framework>`` (this module's
``write`` command), from the newest line, and review the diff before committing: a person changes them.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "frameworks"
MAX_TEXT = 2_000          # longer strings (a taint stub's content) are compared by hash


def plugin_class(framework: str) -> type:
    from agent.plugins.frameworks.frontend.plugin import AngularFrameworkPlugin, ReactFrameworkPlugin, VueFrameworkPlugin
    from agent.plugins.frameworks.laravel.plugin import LaravelFrameworkPlugin
    from agent.plugins.frameworks.symfony.plugin import SymfonyFrameworkPlugin

    return {"laravel": LaravelFrameworkPlugin, "symfony": SymfonyFrameworkPlugin, "vue": VueFrameworkPlugin,
            "angular": AngularFrameworkPlugin, "react": ReactFrameworkPlugin}[framework]


def frameworks() -> list[str]:
    return sorted(path.name for path in FIXTURES.iterdir() if (path / "scenario").is_dir())


def lines(framework: str) -> list[Path]:
    """Committed major-line fixtures, oldest first; none when the framework has no fixture folder."""
    if not (FIXTURES / framework).is_dir():
        return []
    found = [path for path in (FIXTURES / framework).iterdir() if path.name.isdigit() and (path / "fixture.json").is_file()]
    return sorted(found, key=lambda path: int(path.name))


def fixture_info(fixture: Path) -> dict[str, Any]:
    return json.loads((fixture / "fixture.json").read_text(encoding="utf-8"))


@contextmanager
def working_copy(fixture: Path) -> Iterator[Path]:
    """A throwaway copy, so exporting facts never writes into the committed fixture."""
    with tempfile.TemporaryDirectory(prefix=f"fixture-{fixture.parent.name}-{fixture.name}-") as root:
        target = Path(root) / "app"
        shutil.copytree(fixture, target, ignore=shutil.ignore_patterns("fixture.json"))
        yield target


def _plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_plain(item) for item in value]
        return sorted(items, key=_key) if isinstance(value, (set, frozenset)) else items
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return f"sha256:{hashlib.sha256(value.encode()).hexdigest()} ({len(value)} chars)"
    return value


def _key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _skeleton_lines_dropped(record: Any, scenario: set[str]) -> Any:
    """A record about a skeleton file keeps its file but not its line: skeletons shift lines between releases."""
    if isinstance(record, dict) and "line" in record:
        where = record.get("file") or record.get("source")
        if isinstance(where, str) and where not in scenario:
            return {**record, "line": None}
    return record


def snapshot(framework: str, fixture: Path) -> dict[str, list]:
    """``{capability: records in canonical order}`` the plugin gives on one fixture.

    Lines are compared only in files the scenario wrote (``fixture.json`` ``scenario``).
    """
    scenario = set(fixture_info(fixture).get("scenario") or [])
    from agent.core.revision import RevisionContext
    from agent.core.workspace import Workspace

    plugin = plugin_class(framework)()
    result: dict[str, list] = {}
    with working_copy(fixture) as root:
        context = RevisionContext.from_directory(root)
        from agent.plugins.frameworks.frontend.plugin import _FrontendFrameworkPlugin

        if callable(getattr(plugin, "provide", None)):
            for capability in plugin.capabilities:
                records = [_skeleton_lines_dropped(_plain(record), scenario)
                           for record in plugin.provide(capability, context) or []]
                if records:
                    result[capability.value] = sorted(records, key=_key)
        # Front ends give their UI map through analyze(), next to the page_routes they provide.
        if not callable(getattr(plugin, "provide", None)) or isinstance(plugin, _FrontendFrameworkPlugin):
            data = plugin.analyze(Workspace(context.root)).data or {}
            routes = [{key: route.get(key) for key in ("method", "uri", "action", "file")} for route in data.get("routes") or []]
            components = (data.get("frontend") or {}).get("components") or []
            calls = [{key: call.get(key) for key in ("method", "url", "file", "client")}
                     for call in (data.get("ui_map") or {}).get("http_calls") or []]
            result["ui_map"] = sorted([{"route": route} for route in routes] + [{"component": c} for c in components]
                                      + [{"http_call": call} for call in calls], key=_key)
    return result


def detection(framework: str, fixture: Path) -> tuple[float, str | None, str]:
    """``(confidence, detected version, installed version source)`` on a working copy of the fixture."""
    from agent.core.types import Project

    plugin = plugin_class(framework)()
    with working_copy(fixture) as root:
        detected = plugin.detect(Project.from_path(root))
        return detected.confidence, detected.version, plugin.installed_version(root).source


def expected(framework: str) -> dict[str, list]:
    folder = FIXTURES / framework / "expected"
    return {path.stem: sorted(json.loads(path.read_text(encoding="utf-8")), key=_key)
            for path in sorted(folder.glob("*.json"))}


def write(framework: str) -> Path:
    """Write ``expected/`` from the newest committed line; stale capability files are removed."""
    newest = lines(framework)[-1]
    records = snapshot(framework, newest)
    folder = FIXTURES / framework / "expected"
    folder.mkdir(exist_ok=True)
    for stale in folder.glob("*.json"):
        if stale.stem not in records:
            stale.unlink()
    for capability, rows in records.items():
        (folder / f"{capability}.json").write_text(json.dumps(rows, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")
    print(f"{framework}: {len(records)} capabilities from line {newest.name} written to {folder}")
    return folder


def allowed_majors(supported: Any) -> list[int]:
    """Major lines a ``VersionRange`` allows; ``ValueError`` when it has no lower or no upper bound."""
    lower = [bound for op, bound in supported.comparators if op in (">=", ">", "=", "==")]
    upper = [(op, bound) for op, bound in supported.comparators if op in ("<", "<=", "=", "==")]
    if not lower or not upper:
        raise ValueError(f"range {supported} needs a lower and an upper bound")
    first = max(bound for bound in lower)[0]
    last = min((bound[0] - 1 if op == "<" and bound[1:] == (0, 0) else bound[0]) for op, bound in upper)
    return list(range(first, last + 1))


def missing_lines(framework: str, supported: Any | None = None) -> list[int]:
    """Allowed major lines of the framework's own package with no committed fixture (rule 16)."""
    from agent.core.knowledge_data import knowledge_for

    knowledge = knowledge_for(plugin_class(framework)())
    supported = supported if supported is not None else knowledge.packages[0].supported
    if supported is None:                      # supported: null, no line verified yet
        return []
    have = {int(fixture.name) for fixture in lines(framework) if supported.contains(fixture_info(fixture)["version"])}
    return [major for major in allowed_majors(supported) if major not in have]


def differences(framework: str, fixture: Path) -> dict[str, dict[str, list]]:
    """Per capability, the records missing from and added to the fixture's output compared with ``expected/``."""
    want, got = expected(framework), snapshot(framework, fixture)
    found = {}
    for capability in sorted(set(want) | set(got)):
        wanted = {_key(row) for row in want.get(capability, [])}
        given = {_key(row) for row in got.get(capability, [])}
        if wanted != given:
            found[capability] = {"missing": sorted(wanted - given), "added": sorted(given - wanted)}
    return found


if __name__ == "__main__":
    command, *names = sys.argv[1:] or ["help"]
    if command == "write" and names:
        for name in names:
            write(name)
    elif command == "diff" and names:
        for name in names:
            for line in lines(name):
                print(name, line.name, json.dumps(differences(name, line), indent=1) or "{}")
    else:
        print("usage: python -m tests.framework_fixtures write|diff <framework> ...")
        sys.exit(2)
