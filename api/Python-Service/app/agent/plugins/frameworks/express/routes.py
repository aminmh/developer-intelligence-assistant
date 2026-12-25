"""Express ``route_analysis``: routes from Tree-sitter facts.

Reads ``express()`` apps and ``express.Router()``/``Router()`` routers, ``app.get('/x', ...)``-style calls,
``router.route('/x').get(...).post(...)`` chains, and ``app.use('/prefix', router)`` mounts, also of routers
imported from other files (``require`` or ``import``). Routes added in loops or by libraries are not seen.
"""

from __future__ import annotations

from agent.core.js_facts import JsFacts, JsModule, JsNode
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.javascript.web import express_path, join
from projects.js_ts_index import module_name
from projects.ui_source.parsing import call_arguments, call_name, field, text, unwrap

FRAMEWORK = "express"
_VERBS = {"get", "post", "put", "patch", "delete", "options", "head", "all"}
Key = tuple[str, str]   # (module path, variable)


def _is_router_call(value: JsNode, module: JsModule) -> str | None:
    """'app' for ``express()``, 'router' for ``express.Router()`` / ``Router()``, else None."""
    node = unwrap(value.node)
    if node is None or node.type != "call_expression":
        return None
    target, function = call_name(node, value.parsed.source)
    local = target or function
    imported = module.imports.get(local.split(".")[0])
    from_express = imported is not None and imported.specifier == "express"
    if not target and from_express and imported.name in ("default", "*"):
        return "app"
    if function == "Router" and (from_express or (target and module.imports.get(target) and
                                                  module.imports[target].specifier == "express")):
        return "router"
    return None


def _objects(facts: JsFacts) -> dict[Key, str]:
    found: dict[Key, str] = {}
    for module in facts.files():
        for name, value in module.declarations.items():
            kind = _is_router_call(value, module)
            if kind:
                found[(module.path, name)] = kind
        # routers created and exported in one go: module.exports = express.Router() is rare; skip
    return found


def _key(facts: JsFacts, module: JsModule, name: str, objects: dict[Key, str]) -> Key | None:
    if (module.path, name) in objects:
        return module.path, name
    found = facts.target(module, name)
    if found and (found[0].path, found[1]) in objects:
        return found[0].path, found[1]
    return None


def _handler(args: list, source: bytes) -> str | None:
    if not args:
        return None
    last = unwrap(args[-1])
    if last.type in ("identifier", "member_expression"):
        return text(last, source)[:200]
    return None


def provide_routes(context: RevisionContext, facts: JsFacts) -> list[RouteRecord]:
    objects = _objects(facts)
    if not objects:
        return []
    mounts: list[tuple[Key, Key, str]] = []       # (parent, child, prefix)
    declared: list[tuple[Key, tuple[str, ...], str, str | None, str, int]] = []
    for module in facts.files():
        for item in module.nodes():
            node, source = item.node, item.parsed.source
            if node.type != "call_expression":
                continue
            target, function = call_name(node, source)
            args = call_arguments(node)
            if function == "use" and target and len(args) >= 2:
                parent = _key(facts, module, target, objects)
                prefix = facts.string(JsNode(item.parsed, args[0]), module)
                if parent is None or prefix is None:
                    continue
                for arg in args[1:]:
                    child = unwrap(arg)
                    if child.type == "identifier":
                        key = _key(facts, module, text(child, source), objects)
                        if key is not None:
                            mounts.append((parent, key, prefix))
                    elif child.type == "call_expression":  # app.use('/x', require('./routes/x'))
                        inner_target, inner_function = call_name(child, source)
                        inner_args = call_arguments(child)
                        if inner_function == "require" and inner_args:
                            from agent.core.js_facts import _resolve
                            spec = facts.string(JsNode(item.parsed, inner_args[0]), module)
                            path = _resolve(module.path, spec or "", set(facts.modules)) if spec else None
                            other = facts.modules.get(path) if path else None
                            exported = other.exports.get("default") if other else None
                            if other is not None and exported is not None and unwrap(exported.node).type == "identifier":
                                name = text(unwrap(exported.node), exported.parsed.source)
                                if (other.path, name) in objects:
                                    mounts.append((parent, (other.path, name), prefix))
            elif function in _VERBS and target and args:
                owner = unwrap(field(field(node, "function"), "object"))
                path_value = facts.string(JsNode(item.parsed, args[0]), module)
                if owner is None:
                    continue
                if owner.type == "call_expression" and call_name(owner, source)[1] == "route":
                    # router.route('/x').get(h) — possibly chained: .route('/x').get(a).post(b)
                    base_target, _ = call_name(owner, source)
                    route_args = call_arguments(owner)
                    key = _key(facts, module, base_target, objects)
                    path_value = facts.string(JsNode(item.parsed, route_args[0]), module) if route_args else None
                    if key is not None and path_value is not None:
                        declared.append((key, (function.upper(),), path_value, _handler(args, source), module.path, item.line))
                    continue
                chain = owner
                while chain is not None and chain.type == "call_expression" and call_name(chain, source)[1] in _VERBS:
                    chain = unwrap(field(field(chain, "function"), "object"))
                if chain is not None and chain is not owner and chain.type == "call_expression" \
                        and call_name(chain, source)[1] == "route":
                    base_target, _ = call_name(chain, source)
                    route_args = call_arguments(chain)
                    key = _key(facts, module, base_target, objects)
                    route_path = facts.string(JsNode(item.parsed, route_args[0]), module) if route_args else None
                    if key is not None and route_path is not None:
                        declared.append((key, (function.upper(),), route_path, _handler(args, source), module.path, item.line))
                    continue
                key = _key(facts, module, target, objects)
                if key is None or path_value is None or not path_value.startswith(("/", "*")):
                    continue  # app.get('env') reads a setting; route paths start with a slash
                declared.append((key, (function.upper() if function != "all" else "ANY",), path_value,
                                 _handler(args[1:], source), module.path, item.line))
    roots = {key for key, kind in objects.items() if kind == "app"}

    def prefixes(key: Key, depth: int = 0) -> list[str]:
        if key in roots or depth > 8:
            return [""]
        parents = [(parent, prefix) for parent, child, prefix in mounts if child == key and parent != key]
        if not parents:
            return [""]
        return list(dict.fromkeys(join(base, prefix) for parent, prefix in parents
                                  for base in prefixes(parent, depth + 1)))

    records = []
    for key, methods, path, handler, file, line in declared:
        for prefix in prefixes(key):
            full = join(prefix, path) if path != "*" else join(prefix) + "*"
            if path.endswith("/") and len(path) > 1:
                full += "/"
            records.append(RouteRecord(framework=FRAMEWORK, methods=methods, path=express_path(full),
                                       handler=handler, file=file, line=line, symbol=_symbol(facts, file, handler)))
    return records


def _symbol(facts: JsFacts, file: str, handler: str | None) -> str | None:
    """The code graph's name for a handler passed by name: the module that defines it, following imports."""
    module = facts.modules.get(file)
    if module is None or not handler or not handler.isidentifier():
        return None
    found = facts.target(module, handler)
    return f"{module_name(found[0].path)}\\{found[1]}" if found else None
