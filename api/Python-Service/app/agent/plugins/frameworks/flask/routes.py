"""Flask ``route_analysis``: URL rules from Python facts.

Reads ``Flask()`` and ``Blueprint(url_prefix=...)`` objects, ``register_blueprint(bp, url_prefix=...)`` edges
(the registration prefix replaces the blueprint's own, as Flask does), ``@app.route(..., methods=[...])``,
``@bp.get(...)``-style shortcuts and ``add_url_rule`` with plain or ``MethodView.as_view`` view functions.
Apps built inside a factory (``def create_app(): app = Flask(__name__)``) are read too. Rules added in loops
or by extensions are not seen.
"""

from __future__ import annotations

import ast
import re

from agent.core.python_facts import PythonFacts, PythonModule, argument, call_name, dotted, keyword
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.python.web import ObjectKey, handler_name, join, mounted_prefixes, object_key

FRAMEWORK = "flask"
_SHORTCUTS = {"get", "post", "put", "patch", "delete"}
_VIEW_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


def normalize_path(path: str) -> str:
    """``/users/<int:user_id>`` → ``/users/{user_id}``."""
    return re.sub(r"<(?:[^:<>]+:)?(\w+)>", r"{\1}", path)


def _objects(facts: PythonFacts) -> tuple[dict[ObjectKey, str], dict[ObjectKey, str]]:
    """Every name assigned ``Flask(...)`` or ``Blueprint(...)``, at module level or inside a factory."""
    kinds: dict[ObjectKey, str] = {}
    own: dict[ObjectKey, str] = {}
    for module in facts.files():
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
                continue
            callee = (call_name(node.value) or "").rsplit(".", 1)[-1]
            if callee not in ("Flask", "Blueprint"):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    key = (module.name, target.id)
                    kinds[key] = "app" if callee == "Flask" else "blueprint"
                    own[key] = facts.string(keyword(node.value, "url_prefix"), module) or ""
    return kinds, own


def _views(facts: PythonFacts, module: PythonModule, view: ast.AST | None) -> list[tuple[tuple[str, ...], str | None]]:
    """(methods, handler) pairs of a ``view_func``: one per method a ``MethodView`` defines, or one for a
    function (methods empty: the rule's own ``methods`` decide)."""
    if isinstance(view, ast.Call) and (call_name(view) or "").endswith(".as_view"):
        cls_name = (call_name(view) or "").rsplit(".", 1)[0]
        found = facts.definition(module.resolve(cls_name) or f"{module.name}.{cls_name}")
        if found and isinstance(found[1], ast.ClassDef):
            defined = [n.name for n in found[1].body
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in _VIEW_METHODS]
            if defined:
                return [((m.upper(),), handler_name(found[0], m, found[1].name)) for m in defined]
            return [(("ANY",), handler_name(found[0], "dispatch_request", found[1].name))]
        return [((), None)]
    name = dotted(view)
    found = facts.definition(module.resolve(name) or f"{module.name}.{name}") if name else None
    return [((), handler_name(found[0], name.rsplit(".", 1)[-1]) if found and name else None)]


def provide_routes(context: RevisionContext, facts: PythonFacts) -> list[RouteRecord]:
    kinds, own = _objects(facts)
    if not kinds:
        return []
    edges: list[tuple[ObjectKey | None, ObjectKey, str | None]] = []
    for module in facts.files():
        for call in (n for n in ast.walk(module.tree) if isinstance(n, ast.Call)):
            name = call_name(call) or ""
            if name.endswith(".register_blueprint"):
                parent = object_key(facts, module, name.rsplit(".", 1)[0], kinds)
                child = object_key(facts, module, dotted(argument(call, 0, "blueprint")), kinds)
                if child is not None:
                    prefix_node = keyword(call, "url_prefix")
                    edges.append((parent if parent and kinds[parent] == "blueprint" else None, child,
                                  facts.string(prefix_node, module) if prefix_node is not None else None))
    roots = {key for key, kind in kinds.items() if kind == "app"}
    prefixes = {key: mounted_prefixes(key, own, edges, roots, include_overrides=True) for key in kinds}
    records: list[RouteRecord] = []

    def add(key: ObjectKey, rule: str, methods: tuple[str, ...], handler: str | None, module: PythonModule,
            line: int, endpoint: str | None) -> None:
        for prefix in prefixes[key]:
            records.append(RouteRecord(framework=FRAMEWORK, methods=methods, path=normalize_path(join(prefix, rule)),
                                       handler=handler, file=module.path, line=line, name=endpoint))

    for module in facts.files():
        for node in ast.walk(module.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                        continue
                    verb = decorator.func.attr
                    key = object_key(facts, module, dotted(decorator.func.value), kinds)
                    rule = facts.string(argument(decorator, 0, "rule"), module)
                    if key is None or rule is None or (verb != "route" and verb not in _SHORTCUTS):
                        continue
                    methods = (tuple(m.upper() for m in facts.strings(keyword(decorator, "methods"), module)) or ("GET",)
                               if verb == "route" else (verb.upper(),))
                    add(key, rule, methods, handler_name(module, node.name), module, decorator.lineno,
                        facts.string(keyword(decorator, "endpoint"), module))
            elif isinstance(node, ast.Call) and (call_name(node) or "").endswith(".add_url_rule"):
                key = object_key(facts, module, (call_name(node) or "").rsplit(".", 1)[0], kinds)
                rule = facts.string(argument(node, 0, "rule"), module)
                if key is None or rule is None:
                    continue
                declared = tuple(m.upper() for m in facts.strings(keyword(node, "methods"), module))
                endpoint = facts.string(argument(node, 1, "endpoint"), module)
                for view_methods, handler in _views(facts, module, argument(node, 2, "view_func")):
                    add(key, rule, declared or view_methods or ("GET",), handler, module, node.lineno, endpoint)
    return records
