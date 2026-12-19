"""NestJS ``route_analysis``: routes from controller and method decorators in Tree-sitter facts.

``@Controller('users')`` (a string, ``{ path }`` or an array) plus ``@Get(':id')``-style method decorators,
under the prefix ``app.setGlobalPrefix('api')`` sets. ``RouterModule`` trees, versioning and routes built at
run time are not read.
"""

from __future__ import annotations

from agent.core.js_facts import JsFacts, JsNode, decorators
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.javascript.web import express_path, join
from projects.frontend.parsing import call_arguments, call_name, field, object_pairs, text, unwrap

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


def provide_routes(context: RevisionContext, facts: JsFacts) -> list[RouteRecord]:
    prefix = global_prefix(facts)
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
                            records.append(RouteRecord(
                                framework=FRAMEWORK, methods=(verb,), path=express_path(join(prefix, base, path)),
                                handler=f"{class_name}::{text(method_name, parsed.source)}" if method_name is not None else class_name,
                                file=module.path, line=parsed.line(decorator)))
    return records
