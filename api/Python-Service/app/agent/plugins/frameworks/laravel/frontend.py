"""Laravel frontend inventory (blade views + components) and view references.

Answers "where is the login page?", "which views exist?":
  * views       — resources/views/**/*.blade.php as dotted names
                  (resources/views/dashboard/home.blade.php => dashboard.home),
                  from the file list (templates are data, not PHP source)
  * components  — resources/views/components/** (blade) and classes declared
                  under app/View/Components (from PHP facts)
  * renderers   — which routes/controllers reference a view, from PHP facts:
                  - Route::view('/uri', 'view.name')
                  - view('view.name') inside a route closure
                  - view('view.name') / ->view('view.name') calls in controllers

Explicit calls only — name-matching heuristics are left out to stay honest.
No PHP is parsed here (spec: language-fact-producers, rule 1).

``extract_frontend(facts, paths)`` returns ``{"views": [{name, file}],
"components": [{name, file, kind}], "route_view_links": [{uri, view, file}],
"controller_view_links": [{controller, views}]}``.
"""

from __future__ import annotations

from typing import Any, Iterable

from agent.core.facts import PhpFacts, argument, literal_str, short_name

VIEWS_DIR = "resources/views/"
BLADE_COMPONENTS_DIR = "resources/views/components/"
CLASS_COMPONENTS_DIR = "app/View/Components/"
CONTROLLERS_DIR = "app/Http/Controllers/"
_CLOSURE_VERBS = {"get", "post", "put", "patch", "delete"}


def _dotted(path: str) -> str:
    """resources/views/dashboard/home.blade.php -> dashboard.home"""
    return path.replace(".blade.php", "").replace(VIEWS_DIR, "").replace("/", ".")


def _views_named(call: dict[str, Any]) -> list[tuple[int, str]]:
    """``(line, view)`` for ``view('x')`` / ``->view('x')`` in one call record and its chain."""
    found = []
    if call.get("name") == "view" and call.get("kind") in ("function", "method"):
        name = literal_str(argument(call.get("args") or [], 0))
        if name:
            found.append((int(call.get("line") or 0), name))
    for step in call.get("chain") or []:
        if step.get("name") == "view":
            name = literal_str(argument(step.get("args") or [], 0))
            if name:
                found.append((int(step.get("line") or call.get("line") or 0), name))
    return found


def _inside(call: dict[str, Any], root_id: Any, by_id: dict[Any, dict[str, Any]]) -> bool:
    seen: set[Any] = set()
    parent = call.get("parent")
    while parent is not None and parent not in seen:
        if parent == root_id:
            return True
        seen.add(parent)
        parent = (by_id.get(parent) or {}).get("parent")
    return False


def _route_views(facts: PhpFacts, file: dict[str, Any]) -> list[dict[str, Any]]:
    name = str(file.get("path") or "").rsplit("/", 1)[-1]
    calls = sorted(file.get("calls") or [], key=lambda c: c.get("id") or 0)
    by_id = {c.get("id"): c for c in calls}
    out = []
    for call in calls:
        if call.get("kind") != "static" or short_name(call.get("class")) != "Route":
            continue
        args = call.get("args") or []
        if call.get("name") == "view":
            uri, view = literal_str(argument(args, 0), facts), literal_str(argument(args, 1), facts)
            if uri is not None and view:
                out.append({"uri": uri, "view": view, "file": name})
            continue
        if call.get("name") not in _CLOSURE_VERBS:
            continue
        uri = literal_str(argument(args, 0), facts)
        if uri is None or not any(isinstance(a.get("value"), dict) and a["value"].get("closure") for a in args):
            continue
        for inner in calls:
            if _inside(inner, call.get("id"), by_id):
                out += [{"uri": "/" + uri.strip("/"), "view": view, "file": name} for _line, view in _views_named(inner)]
    return out


def extract_frontend(facts: PhpFacts, paths: Iterable[str] = ()) -> dict[str, Any]:
    """Views + components inventory with explicit route/controller renderers.

    ``paths`` = relative paths of the framework root's files (blade templates are
    listed by name); PHP classes and calls come from ``facts``.
    """
    paths = sorted(paths)
    views = [{"name": _dotted(rel), "file": rel} for rel in paths
             if rel.endswith(".blade.php") and not rel.startswith(BLADE_COMPONENTS_DIR)]

    files = sorted(facts.files(), key=lambda f: str(f.get("path") or ""))
    components: list[dict[str, Any]] = []
    for file in files:
        rel = str(file.get("path") or "")
        if rel.startswith(CLASS_COMPONENTS_DIR) and rel.endswith(".php"):
            cls = next((c for c in file.get("classes") or [] if not c.get("anonymous")), None)
            components.append({"name": cls["name"] if cls else rel.rsplit("/", 1)[-1][:-4], "file": rel, "kind": "class"})
    components += [{"name": _dotted(rel).rsplit(".", 1)[-1], "file": rel, "kind": "blade"}
                   for rel in paths if rel.startswith(BLADE_COMPONENTS_DIR)]

    route_views: list[dict[str, Any]] = []
    controller_views: list[dict[str, Any]] = []
    for file in files:
        rel = str(file.get("path") or "")
        if rel.startswith("routes/") and rel.count("/") == 1 and rel.endswith(".php"):
            route_views += _route_views(facts, file)
        elif rel.startswith(CONTROLLERS_DIR):
            found = sorted(item for call in file.get("calls") or [] for item in _views_named(call))
            names = list(dict.fromkeys(view for _line, view in found))
            if names:
                controller_views.append({"controller": rel, "views": names})

    return {
        "views": views,
        "components": components,
        "route_view_links": route_views,
        "controller_view_links": controller_views,
    }
