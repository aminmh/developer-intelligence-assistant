"""Django ``route_analysis``: URL patterns from Python facts, starting at ``ROOT_URLCONF``.

Follows ``path()``, ``re_path()`` and legacy ``url()`` entries of ``urlpatterns`` (also ``+=``), and
``include('app.urls')``, ``include([...])`` and ``include((patterns, 'app'))``. Function views answer any method
unless decorated with ``require_GET``/``require_POST``/``require_safe``/``require_http_methods`` or DRF's
``api_view``; class views answer the methods they define (``get``, ``post``…) and viewsets the methods their
``as_view({...})`` mapping names. DRF routers (``DefaultRouter``/``SimpleRouter``) are expanded from their
``register()`` calls the way DRF builds them: list and detail routes for the actions a viewset has (its own methods,
DRF's mixins and generic viewsets), ``@action`` routes, ``trailing_slash`` and the lookup name; they are reached
through ``include(router.urls)``, ``urlpatterns += router.urls`` or ``[...] + router.urls``.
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
        if any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in targets):
            items += _pattern_parts(value)
        # urlpatterns.append(path(...)) / urlpatterns.extend([...])
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            name = call_name(node.value) or ""
            if name == "urlpatterns.append" and node.value.args:
                items.append(node.value.args[0])
            elif name == "urlpatterns.extend" and node.value.args and isinstance(node.value.args[0], (ast.List, ast.Tuple)):
                items += node.value.args[0].elts
    return items


def _pattern_parts(value: ast.AST | None) -> list[ast.AST]:
    """Items of ``[...]``, ``(...)``, ``a + b`` and ``router.urls`` (kept whole, read by the router reader)."""
    if isinstance(value, (ast.List, ast.Tuple)):
        return list(value.elts)
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        return _pattern_parts(value.left) + _pattern_parts(value.right)
    if isinstance(value, ast.Attribute) and value.attr == "urls":
        return [value]
    return []


# DRF: actions per generic viewset and mixin, and the method each standard action answers on its route.
_VIEWSET_ACTIONS = {
    "ModelViewSet": ("list", "create", "retrieve", "update", "partial_update", "destroy"),
    "ReadOnlyModelViewSet": ("list", "retrieve"),
    "ListModelMixin": ("list",), "CreateModelMixin": ("create",), "RetrieveModelMixin": ("retrieve",),
    "UpdateModelMixin": ("update", "partial_update"), "DestroyModelMixin": ("destroy",),
}
_LIST_ACTIONS = {"list": "GET", "create": "POST"}
_DETAIL_ACTIONS = {"retrieve": "GET", "update": "PUT", "partial_update": "PATCH", "destroy": "DELETE"}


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
            if isinstance(item, ast.Attribute) and item.attr == "urls":
                self.router(module, item, prefix, item.lineno)
                continue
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
        if isinstance(target, ast.Attribute) and target.attr == "urls":  # include(router.urls)
            self.router(module, target, prefix, call.lineno)
            return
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

    def router(self, module: PythonModule, urls: ast.Attribute, prefix: str, line: int) -> None:
        """Routes of a DRF router from its ``register()`` calls, as ``SimpleRouter.get_routes`` builds them."""
        reference = dotted(urls.value)
        found = self.facts.definition(module.resolve(reference) or f"{module.name}.{reference}") if reference else None
        if found is None or not isinstance(found[1], ast.Assign) or not isinstance(found[1].value, ast.Call):
            self.unread.append(f"{reference or '…'}.urls in {module.path}:{line} is built at run time")
            return
        owner, assign = found
        kind = (call_name(assign.value) or "").rsplit(".", 1)[-1]
        if not kind.endswith("Router"):
            self.unread.append(f"{reference}.urls in {module.path}:{line} is not a DRF router")
            return
        slash_node = keyword(assign.value, "trailing_slash")
        slash = "" if isinstance(slash_node, ast.Constant) and slash_node.value in (False, "") else "/"
        name = assign.targets[0].id if isinstance(assign.targets[0], ast.Name) else reference
        if kind == "DefaultRouter":
            self.records.append(RouteRecord(framework=FRAMEWORK, methods=("GET",), path=join(prefix, "/"),
                                            handler=None, file=owner.path, line=assign.lineno, name="api-root"))
        for node in ast.walk(owner.tree):
            if not (isinstance(node, ast.Call) and call_name(node) == f"{name}.register"):
                continue
            route = self.facts.string(argument(node, 0, "prefix"), owner)
            viewset = dotted(argument(node, 1, "viewset"))
            target = self.facts.definition(owner.resolve(viewset) or f"{owner.name}.{viewset}") if viewset else None
            if route is None or target is None or not isinstance(target[1], ast.ClassDef):
                self.unread.append(f"{name}.register(...) in {owner.path}:{node.lineno} names no viewset of this project")
                continue
            self.viewset(target[0], target[1], join(prefix, route).rstrip("/"), slash, owner.path, node.lineno)

    def _viewset_parts(self, module: PythonModule, node: ast.ClassDef, depth: int = 0) -> tuple[set[str], list, str | None]:
        """Standard actions, ``@action`` methods and the lookup name of a viewset, through its project bases."""
        actions: set[str] = set()
        extra: list[tuple[ast.AST, ast.Call]] = []
        lookup: str | None = None
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if item.name in _LIST_ACTIONS or item.name in _DETAIL_ACTIONS:
                    actions.add(item.name)
                for decorator in item.decorator_list:
                    if isinstance(decorator, ast.Call) and (call_name(decorator) or "").rsplit(".", 1)[-1] == "action":
                        extra.append((item, decorator))
            elif isinstance(item, ast.Assign) and lookup is None:
                for target in item.targets:
                    if isinstance(target, ast.Name) and target.id in ("lookup_url_kwarg", "lookup_field"):
                        value = self.facts.string(item.value, module)
                        if value and (target.id == "lookup_url_kwarg" or lookup is None):
                            lookup = value
        for base in node.bases:
            base_name = dotted(base) or ""
            actions.update(_VIEWSET_ACTIONS.get(base_name.rsplit(".", 1)[-1], ()))
            found = self.facts.definition(module.resolve(base_name) or f"{module.name}.{base_name}") if base_name else None
            if found and isinstance(found[1], ast.ClassDef) and depth < 6:
                more, more_extra, more_lookup = self._viewset_parts(found[0], found[1], depth + 1)
                actions |= more
                extra += more_extra
                lookup = lookup or more_lookup
        return actions, extra, lookup

    def viewset(self, module: PythonModule, node: ast.ClassDef, base: str, slash: str, file: str, line: int) -> None:
        actions, extra, lookup = self._viewset_parts(module, node)
        detail = f"{base}/{{{lookup or 'pk'}}}"

        def add(method: str, path: str, action: str) -> None:
            self.records.append(RouteRecord(framework=FRAMEWORK, methods=(method,), path=path + slash,
                                            handler=handler_name(module, action, node.name), file=file, line=line))

        for action, method in _LIST_ACTIONS.items():
            if action in actions:
                add(method, base, action)
        for action, method in _DETAIL_ACTIONS.items():
            if action in actions:
                add(method, detail, action)
        for function, decorator in extra:
            is_detail = keyword(decorator, "detail")
            url_path = self.facts.string(keyword(decorator, "url_path"), module) or function.name  # type: ignore[attr-defined]
            methods = [m.upper() for m in self.facts.strings(keyword(decorator, "methods"), module)] or ["GET"]
            path = f"{detail if isinstance(is_detail, ast.Constant) and is_detail.value is True else base}/{url_path}"
            for method in methods:
                add(method, path, function.name)  # type: ignore[attr-defined]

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
