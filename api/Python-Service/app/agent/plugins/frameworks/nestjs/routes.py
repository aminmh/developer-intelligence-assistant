"""NestJS ``route_analysis``: routes from controller and method decorators in Tree-sitter facts.

``@Controller('users')`` (a string, ``{ path }`` or an array) plus ``@Get(':id')``-style method decorators,
under the prefix ``app.setGlobalPrefix('api')`` sets. ``RouterModule.register([...])`` trees give a module (and its
``children``) a path; a controller gets the path of the ``@Module`` that lists it in ``controllers``. Versioning and
routes built at run time are not read.
"""

from __future__ import annotations

from agent.core.js_facts import JsFacts, JsNode, decorators
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.javascript.web import express_path, join
from projects.js_ts_index import module_name
from projects.ui_source.parsing import call_arguments, call_name, field, object_pairs, text, unwrap

FRAMEWORK = "nestjs"
_METHODS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "Options": "OPTIONS",
            "Head": "HEAD", "All": "ANY"}


def _paths(facts: JsFacts, module, parsed, args: list) -> list[str]:
    """The path argument of a route decorator: none (""), a string, ``{ path }`` or an array of strings."""
    if not args:
        return [""]
    value = unwrap(args[0])
    if value.type == "object":
        inner = object_pairs(value, parsed.source).get("path")
        value = unwrap(inner) if inner is not None else None
        if value is None:
            return [""]
    if value.type == "array":
        found = [facts.string(JsNode(parsed, item), module) for item in value.named_children]
        return [p for p in found if p is not None] or [""]
    single = facts.string(JsNode(parsed, value), module)
    return [single] if single is not None else []


def global_prefix(facts: JsFacts) -> str:
    for module in facts.files():
        for item in module.nodes():
            if item.node.type == "call_expression" and call_name(item.node, item.parsed.source)[1] == "setGlobalPrefix":
                args = call_arguments(item.node)
                value = facts.string(JsNode(item.parsed, args[0]), module) if args else None
                if value is not None:
                    return value
    return ""


Key = tuple[str, str]   # (file, top-level class name)


def _class_key(facts: JsFacts, module, parsed, node) -> Key | None:
    """The class an identifier names, following one import."""
    node = unwrap(node)
    if node is None or node.type != "identifier":
        return None
    found = facts.target(module, text(node, parsed.source))
    return (found[0].path, found[1]) if found else None


def _route_tree(facts: JsFacts, module, parsed, items, prefix: str, found: dict[Key, str], depth: int = 0) -> None:
    for item in items:
        item = unwrap(item)
        if item is None or depth > 8:
            continue
        if item.type == "identifier":                       # children: [DashboardModule] inherits the parent path
            key = _class_key(facts, module, parsed, item)
            if key is not None:
                found.setdefault(key, prefix)
            continue
        if item.type != "object":
            continue
        pairs = object_pairs(item, parsed.source)
        path = facts.string(JsNode(parsed, pairs["path"]), module) if "path" in pairs else ""
        here = join(prefix, path or "")
        if "module" in pairs:
            key = _class_key(facts, module, parsed, pairs["module"])
            if key is not None:
                found[key] = here
        children = unwrap(pairs.get("children"))
        if children is not None and children.type == "array":
            _route_tree(facts, module, parsed, children.named_children, here, found, depth + 1)


def module_prefixes(facts: JsFacts) -> dict[Key, str]:
    """Controller class → path from ``RouterModule.register`` trees through the ``@Module`` that declares it."""
    modules: dict[Key, str] = {}
    for module in facts.files():
        for item in module.nodes():
            node, parsed = item.node, item.parsed
            if node.type == "call_expression" and call_name(node, parsed.source) == ("RouterModule", "register"):
                args = call_arguments(node)
                routes = unwrap(args[0]) if args else None
                if routes is not None and routes.type == "array":
                    _route_tree(facts, module, parsed, routes.named_children, "", modules)
    controllers: dict[Key, str] = {}
    if not modules:
        return controllers
    for module in facts.files():
        for item in module.nodes():
            node, parsed = item.node, item.parsed
            if node.type not in ("class_declaration", "abstract_class_declaration"):
                continue
            name = field(node, "name")
            key = (module.path, text(name, parsed.source)) if name is not None else None
            if key not in modules:
                continue
            for decorator in decorators(node):
                call = unwrap(decorator.named_children[0]) if decorator.named_children else None
                if call is None or call.type != "call_expression" or call_name(call, parsed.source)[1] != "Module":
                    continue
                args = call_arguments(call)
                listed = unwrap(object_pairs(args[0], parsed.source).get("controllers")) if args else None
                for entry in getattr(listed, "named_children", ()) if listed is not None and listed.type == "array" else ():
                    controller = _class_key(facts, module, parsed, entry)
                    if controller is not None:
                        controllers[controller] = modules[key]
    return controllers


def provide_routes(context: RevisionContext, facts: JsFacts) -> list[RouteRecord]:
    prefix = global_prefix(facts)
    mounted = module_prefixes(facts)
    records = []
    for module in facts.files():
        for item in module.nodes():
            node, parsed = item.node, item.parsed
            if node.type not in ("class_declaration", "abstract_class_declaration"):
                continue
            controller = None
            for decorator in decorators(node):
                call = unwrap(decorator.named_children[0]) if decorator.named_children else None
                if call is not None and call.type == "call_expression" and call_name(call, parsed.source)[1] == "Controller":
                    controller = _paths(facts, module, parsed, call_arguments(call))
            if controller is None:
                continue
            name = field(node, "name")
            class_name = text(name, parsed.source) if name is not None else "?"
            module_path = mounted.get((module.path, class_name), "")
            body = field(node, "body")
            for method in (c for c in getattr(body, "named_children", ()) if c.type == "method_definition"):
                method_name = field(method, "name")
                for decorator in decorators(method):
                    call = unwrap(decorator.named_children[0]) if decorator.named_children else None
                    if call is None or call.type != "call_expression":
                        continue
                    verb = _METHODS.get(call_name(call, parsed.source)[1])
                    if verb is None:
                        continue
                    for base in controller:
                        for path in _paths(facts, module, parsed, call_arguments(call)):
                            handler = f"{class_name}::{text(method_name, parsed.source)}" if method_name is not None else class_name
                            records.append(RouteRecord(
                                framework=FRAMEWORK, methods=(verb,), path=express_path(join(prefix, module_path, base, path)),
                                handler=handler, file=module.path, line=parsed.line(decorator),
                                symbol=f"{module_name(module.path)}\\{handler}" if method_name is not None else None))
    return records
