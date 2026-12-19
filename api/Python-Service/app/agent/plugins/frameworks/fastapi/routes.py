"""FastAPI ``route_analysis``: path operations from Python facts.

Reads ``FastAPI()`` and ``APIRouter(prefix=...)`` objects, ``include_router(router, prefix=...)`` edges,
``@app.get(...)``-style decorators, ``@router.api_route(..., methods=[...])`` and ``add_api_route``. Routes added
at run time (loops, plugins, ``app.mount`` of sub-apps) are not seen.
"""

from __future__ import annotations

import ast
import re

from agent.core.python_facts import PythonFacts, argument, call_name, dotted, keyword
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.python.web import ObjectKey, assigned_calls, handler_name, join, mounted_prefixes, object_key

FRAMEWORK = "fastapi"
_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def normalize_path(path: str) -> str:
    """``/files/{file_path:path}`` → ``/files/{file_path}``."""
    return re.sub(r"\{(\w+):[^}]+\}", r"{\1}", path)


def _objects(facts: PythonFacts) -> tuple[dict[ObjectKey, str], dict[ObjectKey, str]]:
    kinds: dict[ObjectKey, str] = {}
    own: dict[ObjectKey, str] = {}
    for module in facts.files():
        for variable, call in assigned_calls(module, "FastAPI", "APIRouter").items():
            key = (module.name, variable)
            kinds[key] = "app" if (call_name(call) or "").endswith("FastAPI") else "router"
            own[key] = facts.string(keyword(call, "prefix"), module) or ""
    return kinds, own


def provide_routes(context: RevisionContext, facts: PythonFacts) -> list[RouteRecord]:
    kinds, own = _objects(facts)
    if not kinds:
        return []
    edges: list[tuple[ObjectKey | None, ObjectKey, str | None]] = []
    for module in facts.files():
        for call in (n for n in ast.walk(module.tree) if isinstance(n, ast.Call)):
            name = call_name(call) or ""
            if not name.endswith(".include_router"):
                continue
            parent = object_key(facts, module, name.rsplit(".", 1)[0], kinds)
            child = object_key(facts, module, dotted(argument(call, 0, "router")), kinds)
            if child is not None:
                edges.append((parent, child, facts.string(keyword(call, "prefix"), module)))
    roots = {key for key, kind in kinds.items() if kind == "app"}
    prefixes = {key: mounted_prefixes(key, own, edges, roots) for key in kinds}
    records: list[RouteRecord] = []
    for module in facts.files():
        for node in ast.walk(module.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                        continue
                    verb = decorator.func.attr
                    key = object_key(facts, module, dotted(decorator.func.value), kinds)
                    if key is None or (verb not in _VERBS and verb != "api_route"):
                        continue
                    path = facts.string(argument(decorator, 0, "path"), module)
                    if path is None:
                        continue
                    methods = (tuple(m.upper() for m in facts.strings(keyword(decorator, "methods"), module)) or ("GET",)
                               if verb == "api_route" else (verb.upper(),))
                    for prefix in prefixes[key]:
                        records.append(RouteRecord(framework=FRAMEWORK, methods=methods,
                                                   path=normalize_path(join(prefix, path)),
                                                   handler=handler_name(module, node.name), file=module.path,
                                                   line=decorator.lineno,
                                                   name=facts.string(keyword(decorator, "name"), module)))
            elif isinstance(node, ast.Call) and (call_name(node) or "").endswith(".add_api_route"):
                key = object_key(facts, module, (call_name(node) or "").rsplit(".", 1)[0], kinds)
                path = facts.string(argument(node, 0, "path"), module)
                endpoint = dotted(argument(node, 1, "endpoint"))
                if key is None or path is None or not endpoint:
                    continue
                methods = tuple(m.upper() for m in facts.strings(keyword(node, "methods"), module)) or ("GET",)
                target = module.resolve(endpoint) or f"{module.name}.{endpoint}"
                found = facts.definition(target)
                handler = handler_name(found[0], endpoint.rsplit(".", 1)[-1]) if found else None
                for prefix in prefixes[key]:
                    records.append(RouteRecord(framework=FRAMEWORK, methods=methods,
                                               path=normalize_path(join(prefix, path)), handler=handler,
                                               file=module.path, line=node.lineno))
    return records
