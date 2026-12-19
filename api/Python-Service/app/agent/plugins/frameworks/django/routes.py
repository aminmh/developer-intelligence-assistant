"""Django ``route_analysis``: URL patterns from Python facts, starting at ``ROOT_URLCONF``.

Follows ``path()``, ``re_path()`` and legacy ``url()`` entries of ``urlpatterns`` (also ``+=``), and
``include('app.urls')``, ``include([...])`` and ``include((patterns, 'app'))``. Function views answer any method
unless decorated with ``require_GET``/``require_POST``/``require_safe``/``require_http_methods`` or DRF's
``api_view``; class views answer the methods they define (``get``, ``post``…) and viewsets the methods their
``as_view({...})`` mapping names. DRF routers (``include(router.urls)``) register routes at run time and are
reported as not read.
"""

from __future__ import annotations

import ast
import re

from agent.core.python_facts import PythonFacts, PythonModule, argument, call_name, dotted, keyword
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.python.web import handler_name, join

FRAMEWORK = "django"
_VIEW_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
_REQUIRE = {"require_GET": ("GET",), "require_POST": ("POST",), "require_safe": ("GET", "HEAD")}
MAX_DEPTH = 8


def normalize_path(route: str, regex: bool) -> str:
    """``users/<int:pk>/`` → ``users/{pk}/``; ``^users/(?P<pk>\\d+)/$`` → ``users/{pk}/``."""
    if regex:
        route = route.lstrip("^").rstrip("$")
        route = re.sub(r"\(\?P<(\w+)>[^)]*\)", r"{\1}", route)
        route = route.replace("\\.", ".").replace("\\-", "-")
        return route
    return re.sub(r"<(?:[^:<>]+:)?(\w+)>", r"{\1}", route)


def root_urlconfs(facts: PythonFacts) -> list[str]:
    """``ROOT_URLCONF`` values from settings modules; the shallowest ``urls`` module when none is set."""
    found = []
    for module in facts.files():
        if "ROOT_URLCONF" in module.constants:
            value = facts.string(module.constants["ROOT_URLCONF"], module)
            if value:
                found.append(value)
    if found:
        return list(dict.fromkeys(found))
    urls = sorted((m for m in facts.files() if m.name.rsplit(".", 1)[-1] == "urls"), key=lambda m: (m.path.count("/"), m.path))
    return [urls[0].name] if urls else []


def _patterns(module: PythonModule) -> list[ast.AST]:
    items: list[ast.AST] = []
    for node in module.tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AugAssign) else []
        value = getattr(node, "value", None)
        if any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in targets) and isinstance(value, (ast.List, ast.Tuple)):
            items += value.elts
        # urlpatterns.append(path(...)) / urlpatterns.extend([...])
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            name = call_name(node.value) or ""
            if name == "urlpatterns.append" and node.value.args:
                items.append(node.value.args[0])
            elif name == "urlpatterns.extend" and node.value.args and isinstance(node.value.args[0], (ast.List, ast.Tuple)):
                items += node.value.args[0].elts
    return items


def _function_methods(function: ast.AST) -> tuple[str, ...]:
    for decorator in getattr(function, "decorator_list", []):
        name = (dotted(decorator) or call_name(decorator) or "").rsplit(".", 1)[-1]
        if name in _REQUIRE:
            return _REQUIRE[name]
        if isinstance(decorator, ast.Call) and name in ("require_http_methods", "api_view"):
            values = [e.value.upper() for e in getattr(argument(decorator, 0, "http_method_names"), "elts", [])
                      if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if values:
                return tuple(values)
            if name == "api_view":
                return ("GET",)  # DRF's default
    return ("ANY",)


class _Reader:
    def __init__(self, facts: PythonFacts) -> None:
        self.facts = facts
        self.records: list[RouteRecord] = []
        self.unread: list[str] = []

    def walk(self, module_name: str, prefix: str, depth: int, seen: tuple[str, ...]) -> None:
        module = self.facts.module(module_name)
        if module is None or module.name in seen or depth > MAX_DEPTH:
            if module is None:
                self.unread.append(f"URL module {module_name} was not found")
            return
        self.entries(module, _patterns(module), prefix, depth, (*seen, module.name))

    def entries(self, module: PythonModule, items: list[ast.AST], prefix: str, depth: int, seen: tuple[str, ...]) -> None:
        for item in items:
            if not isinstance(item, ast.Call):
                continue
            kind = (call_name(item) or "").rsplit(".", 1)[-1]
            if kind not in ("path", "re_path", "url"):
                continue
            route = self.facts.string(argument(item, 0, "route"), module)
            view = argument(item, 1, "view")
            if route is None or view is None:
                continue
            full = join(prefix, normalize_path(route, regex=kind != "path"))
            if isinstance(view, ast.Call) and (call_name(view) or "").rsplit(".", 1)[-1] == "include":
                self.include(module, view, full, depth, seen)
            else:
                self.view(module, view, full, item.lineno, self.facts.string(keyword(item, "name"), module))

    def include(self, module: PythonModule, call: ast.Call, prefix: str, depth: int, seen: tuple[str, ...]) -> None:
        target = argument(call, 0, "arg")
        if isinstance(target, ast.Tuple) and target.elts:  # include((patterns, app_name))
            target = target.elts[0]
        text = self.facts.string(target, module)
        if text is not None:
            self.walk(text, prefix, depth + 1, seen)
        elif isinstance(target, (ast.List, ast.Tuple)):
            self.entries(module, list(target.elts), prefix, depth + 1, seen)
        elif isinstance(target, ast.Name):  # a module imported as a name: from . import api_urls
            resolved = module.resolve(target.id)
            found = self.facts.module(resolved) if resolved else None
            if found is not None:
                self.walk(found.name, prefix, depth + 1, seen)
            else:
                self.unread.append(f"include({target.id}) in {module.path}:{call.lineno}")
        else:
            self.unread.append(f"include({dotted(target) or '…'}) in {module.path}:{call.lineno} is built at run time")

    def view(self, module: PythonModule, view: ast.AST, path: str, line: int, name: str | None) -> None:
        mapping: dict[str, str] = {}
        if isinstance(view, ast.Call) and (call_name(view) or "").endswith(".as_view"):
            if view.args and isinstance(view.args[0], ast.Dict):  # DRF viewset: as_view({'get': 'list'})
                for key, value in zip(view.args[0].keys, view.args[0].values):
                    if isinstance(key, ast.Constant) and isinstance(value, ast.Constant):
                        mapping[str(key.value)] = str(value.value)
            view = view.func.value  # type: ignore[union-attr]
        reference = dotted(view)
        found = self.facts.definition(module.resolve(reference) or f"{module.name}.{reference}") if reference else None
        if found is None:
            self.records.append(RouteRecord(framework=FRAMEWORK, methods=("ANY",), path=path, handler=None,
                                            file=module.path, line=line, name=name))
            return
        owner, node = found
        if isinstance(node, ast.ClassDef):
            defined = mapping or {m: m for m in (n.name for n in node.body
                                                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
                                  if m in _VIEW_METHODS}
            if not defined:  # a generic view inherits its handlers
                self.records.append(RouteRecord(framework=FRAMEWORK, methods=("ANY",), path=path,
                                                handler=handler_name(owner, "dispatch", node.name), file=module.path,
                                                line=line, name=name))
            for method, action in defined.items():
                self.records.append(RouteRecord(framework=FRAMEWORK, methods=(method.upper(),), path=path,
                                                handler=handler_name(owner, action, node.name), file=module.path,
                                                line=line, name=name))
            return
        self.records.append(RouteRecord(framework=FRAMEWORK, methods=_function_methods(node), path=path,
                                        handler=handler_name(owner, reference.rsplit(".", 1)[-1]),  # type: ignore[union-attr]
                                        file=module.path, line=line, name=name))


def read_routes(facts: PythonFacts) -> tuple[list[RouteRecord], list[str]]:
    reader = _Reader(facts)
    for urlconf in root_urlconfs(facts):
        reader.walk(urlconf, "", 0, ())
    return reader.records, reader.unread


def provide_routes(context: RevisionContext, facts: PythonFacts) -> list[RouteRecord]:
    return read_routes(facts)[0]
