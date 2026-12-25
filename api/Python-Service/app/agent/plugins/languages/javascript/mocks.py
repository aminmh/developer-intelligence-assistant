"""API mocks in front-end tests (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clause 32, Failure 7).

Read from the Tree-sitter facts, never run: MSW handlers (``http.get`` and ``rest.get``), module mocks of an API client
(``vi.mock`` and ``jest.mock`` factories, ``fn.mockResolvedValue``, ``vi.mocked(fn)``, ``vi.spyOn(api, 'get')``),
Playwright ``page.route`` with ``route.fulfill``, Cypress ``cy.intercept``, axios-mock-adapter ``onGet(...).reply``
and JSON fixtures a test imports. Each becomes an ``ApiMockRecord`` with method, address, status and a shape of field
names and JSON types; values are never kept
(@.archcore/agent-test-checks/front-end-mocks-are-checked-against-the-back-end-dia-indexes.adr.md).

A module mock names no address: ``client`` keeps the mocked function (``src/api.ts#getOrders``), and the cross-app
checker finds its request through the UI map. An address or body built at run time is kept with ``resolved=False``.
"""

from __future__ import annotations

import json
import posixpath
from collections.abc import Callable
from typing import Any

from agent.core.js_facts import JsFacts, JsModule
from agent.core.records import ApiMockRecord
from projects.ui_source.parsing import Parsed, call_arguments, field, object_pairs, string_value, text, unwrap, url_template, walk

MAX_FIELDS = 200
MAX_DEPTH = 6
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "all"}
_MSW_PACKAGES = ("msw",)
_RESOLVED_SETTERS = {"mockResolvedValue", "mockResolvedValueOnce", "mockReturnValue", "mockReturnValueOnce"}
_MODULE_MOCKS = {("jest", "mock"), ("jest", "doMock"), ("jest", "unstable_mockModule"), ("vi", "mock"), ("vi", "doMock")}
_MOCKED_WRAPPERS = {("vi", "mocked"), ("jest", "mocked")}
_SPIES = {("vi", "spyOn"), ("jest", "spyOn")}
_AXIOS_REPLIES = {"reply", "replyOnce"}
_PRIMITIVES = {"string": "string", "template_string": "string", "number": "number", "true": "boolean",
               "false": "boolean", "null": "null"}

Reader = Callable[[str], "str | None"]


# --- shapes: field names and JSON types, never values --------------------------------------------------------

class _Shape:
    def __init__(self) -> None:
        self.fields: dict[str, str] = {}
        self.complete = True

    def add(self, path: str, kind: str) -> None:
        if len(self.fields) < MAX_FIELDS:
            self.fields.setdefault(path, kind)
        else:
            self.complete = False

    def result(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted(self.fields.items()))


def _join(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def json_shape(value: Any, shape: _Shape | None = None, prefix: str = "", depth: int = 0) -> _Shape:
    """The shape of a parsed JSON value: ``{"items": [{"id": 1}]}`` → items: array, items[].id: number."""
    shape = shape or _Shape()
    if depth > MAX_DEPTH:
        shape.complete = False
    elif isinstance(value, dict):
        for key, item in value.items():
            path = _join(prefix, str(key))
            shape.add(path, _json_kind(item))
            json_shape(item, shape, path, depth + 1)
    elif isinstance(value, list) and value:
        if isinstance(value[0], (dict, list)):
            json_shape(value[0], shape, prefix + "[]", depth + 1)
        else:
            shape.add(prefix + "[]", _json_kind(value[0]))
    return shape


def _json_kind(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    return "array" if isinstance(value, list) else "object"


class _Reader:
    """What a mock in one test file can see: its module, the facts, and JSON files of the revision."""

    def __init__(self, facts: JsFacts, module: JsModule, parsed: Parsed, read: Reader | None):
        self.facts, self.module, self.parsed, self.read = facts, module, parsed, read
        self.source = parsed.source
        self._constants: dict[str, str] | None = None

    # values -------------------------------------------------------------------------------------------------

    def constants(self) -> dict[str, str]:
        if self._constants is None:
            self._constants = {}
            for name, value in self.module.declarations.items():
                found = self.facts.string(value, self.module)
                if found is not None:
                    self._constants[name] = found
            for name, imported in self.module.imports.items():     # `import { API } from './config'`
                target = self.facts.modules.get(imported.path) if imported.path else None
                if name in self._constants or target is None:
                    continue
                value = target.exports.get(imported.name) or target.declarations.get(imported.name)
                resolved = self.facts.string(value, target) if value else None
                if resolved is not None:
                    self._constants[name] = resolved
        return self._constants

    def address(self, node: Any) -> tuple[str, bool]:
        """The path a mock answers, as the UI map writes request paths; ``("", False)`` when built at run time."""
        node = unwrap(node)
        if node is None:
            return "", False
        if node.type == "regex":
            return text(node, self.source), False
        template = url_template(node, self.source, self.constants())
        if template is None:
            return "", False
        return normalize_address(template), True

    def json_file(self, specifier: str) -> Any:
        if self.read is None:
            return None
        if specifier.startswith("."):
            path = posixpath.normpath(posixpath.join(posixpath.dirname(self.module.path), specifier))
        elif specifier.startswith(("@/", "~/")):
            path = "src/" + specifier[2:]
        else:
            path = specifier
        try:
            content = self.read(path)
            return json.loads(content) if content else None
        except Exception:  # noqa: BLE001 — a missing or broken fixture leaves the shape partial
            return None

    def shape(self, node: Any, shape: _Shape | None = None, prefix: str = "", depth: int = 0) -> _Shape:
        """The shape of an object or array literal; identifiers follow constants and imported JSON fixtures."""
        shape = shape or _Shape()
        node = unwrap(node)
        if node is None or depth > MAX_DEPTH:
            shape.complete = False
            return shape
        if node.type == "object":
            if any(child.type == "spread_element" for child in node.named_children):
                shape.complete = False      # `{...base, id: 1}`: the spread's fields are not known
            for name, value in object_pairs(node, self.source).items():
                path = _join(prefix, name)
                kind = self.kind(value)
                shape.add(path, kind)
                if kind in ("object", "array"):
                    self.shape(value, shape, path, depth + 1)
                elif kind == "unknown":
                    self._follow(value, shape, path, depth)
            return shape
        if node.type == "array":
            items = [c for c in node.named_children if c.type != "comment"]
            if items:
                first = unwrap(items[0])
                kind = self.kind(first)
                if kind in ("object", "array"):
                    self.shape(first, shape, prefix + "[]", depth + 1)
                else:
                    shape.add(prefix + "[]", kind)
            return shape
        self._follow(node, shape, prefix, depth)
        return shape

    def _follow(self, node: Any, shape: _Shape, prefix: str, depth: int) -> None:
        """An identifier: a JSON fixture import or a file-level constant; anything else leaves the shape partial."""
        node = unwrap(node)
        if node is not None and node.type in ("identifier", "shorthand_property_identifier"):
            name = text(node, self.source)
            imported = self.module.imports.get(name)
            if imported is not None and imported.specifier.endswith(".json"):
                value = self.json_file(imported.specifier)
                if value is not None:
                    root = _json_kind(value)
                    if prefix and root in ("object", "array"):
                        shape.fields[prefix] = root
                    json_shape(value, shape, prefix, depth)
                    return
            declared = self.module.declarations.get(name)
            if declared is not None and declared.parsed is self.parsed:
                inner = unwrap(declared.node)
                if inner is not None and inner.type in ("object", "array"):
                    if prefix:
                        shape.fields[prefix] = "object" if inner.type == "object" else "array"
                    self.shape(inner, shape, prefix, depth + 1)
                    return
        shape.complete = False

    def kind(self, node: Any) -> str:
        node = unwrap(node)
        if node is None:
            return "unknown"
        if node.type in _PRIMITIVES:
            return _PRIMITIVES[node.type]
        if node.type in ("object", "array"):
            return node.type
        if node.type == "unary_expression" and text(node, self.source).lstrip("-+").replace(".", "", 1).isdigit():
            return "number"
        if node.type in ("identifier", "shorthand_property_identifier"):
            name = text(node, self.source)
            if name == "undefined":
                return "null"
            imported = self.module.imports.get(name)
            if imported is not None and imported.specifier.endswith(".json"):
                value = self.json_file(imported.specifier)
                return _json_kind(value) if value is not None else "unknown"
            declared = self.module.declarations.get(name)
            if declared is not None and declared.parsed is self.parsed:
                inner = unwrap(declared.node)
                if inner is not None and inner.type in ("object", "array"):
                    return inner.type
        return "unknown"

    def body(self, node: Any) -> tuple[tuple[tuple[str, str], ...], bool]:
        node = unwrap(node)
        if node is not None and node.type == "call_expression":   # JSON.stringify(x), Promise.resolve(x)
            parts = callee(field(node, "function"), self.source)
            args = call_arguments(node)
            if parts in (["JSON", "stringify"], ["Promise", "resolve"]) and args:
                return self.body(args[0])
        if node is None:
            return (), False
        shape = self.shape(node)
        return shape.result(), shape.complete

    def status(self, node: Any, key: str = "status") -> int | None:
        value = object_pairs(node, self.source).get(key)
        return _integer(value, self.source)

    def client(self, node: Any) -> str:
        """The mocked function a module mock stands for: ``src/api.ts#getOrders``."""
        node = unwrap(node)
        if node is None:
            return ""
        if node.type == "identifier":
            name = text(node, self.source)
            imported = self.module.imports.get(name)
            if imported is None:
                return ""
            target = imported.path or imported.specifier
            return f"{target}#{imported.name if imported.name not in ('*',) else name}"
        if node.type == "member_expression":            # api.getOrders with `import * as api`
            owner, prop = field(node, "object"), field(node, "property")
            imported = self.module.imports.get(text(owner, self.source)) if owner is not None else None
            if imported is not None and prop is not None:
                method = text(prop, self.source)
                if imported.name == "*":
                    return f"{imported.path or imported.specifier}#{method}"
                return f"{imported.path or imported.specifier}#{imported.name}.{method}"
        return ""


def _integer(node: Any, source: bytes) -> int | None:
    node = unwrap(node)
    if node is not None and node.type == "number":
        try:
            return int(text(node, source))
        except ValueError:
            return None
    return None


def callee(node: Any, source: bytes) -> list[str] | None:
    if node is None:
        return None
    if node.type == "identifier":
        return [text(node, source)]
    if node.type == "member_expression":
        head = callee(field(node, "object"), source)
        prop = field(node, "property")
        return None if head is None or prop is None else [*head, text(prop, source)]
    return None


def normalize_address(address: str) -> str:
    """``https://api.test/api/orders/:id?x=1`` → ``/api/orders/{id}``; MSW and Playwright wildcards before the path
    go, and ``:name`` parameters are written as the UI map writes them."""
    value = address.strip()
    for scheme in ("http://", "https://"):
        if value.startswith(scheme):
            rest = value[len(scheme):]
            value = rest[rest.find("/"):] if "/" in rest else "/"
    while value.startswith("*"):
        value = value[1:]
    value = value.split("?", 1)[0].split("#", 1)[0]
    if value and not value.startswith("/"):
        value = "/" + value
    segments = ["{" + part[1:] + "}" if part.startswith(":") and len(part) > 1 else part for part in value.split("/")]
    return "/".join(segments).rstrip("/") or "/"


# --- the mock kinds -------------------------------------------------------------------------------------------

def _msw(reader: _Reader, call: Any, parts: list[str]) -> ApiMockRecord | None:
    imported = reader.module.imports.get(parts[0])
    from_msw = imported is not None and imported.specifier.split("/", 1)[0] in _MSW_PACKAGES
    if not from_msw and not (imported is None and parts[0] == "rest"):
        return None
    args = call_arguments(call)
    if len(args) < 2:
        return None
    address, resolved = reader.address(args[0])
    status, shape, complete = None, (), False
    for node in walk(args[1]):
        if node.type in ("call_expression", "new_expression"):
            name = callee(field(node, "function") if node.type == "call_expression" else field(node, "constructor"),
                          reader.source) or []
            inner = call_arguments(node)
            if name[-2:] == ["HttpResponse", "json"] and inner:       # msw 2
                shape, complete = reader.body(inner[0])
                status = reader.status(inner[1]) if len(inner) > 1 else 200
                break
            if name in (["HttpResponse"], ["Response"]) and inner:     # new HttpResponse(JSON.stringify(x), {status})
                shape, complete = reader.body(inner[0])
                status = reader.status(inner[1]) if len(inner) > 1 else 200
                break
            if name[-2:] == ["ctx", "json"] and inner:                 # msw 1: res(ctx.status(201), ctx.json(x))
                shape, complete = reader.body(inner[0])
            if name[-2:] == ["ctx", "status"] and inner:
                status = _integer(inner[0], reader.source)
    if shape and status is None:
        status = 200
    method = parts[1].upper() if parts[1] != "all" else "*"
    return ApiMockRecord(method=method, address=address, status=status, shape=shape, line=reader.parsed.line(call),
                         source="msw", resolved=resolved and complete)


def _page_route(reader: _Reader, call: Any) -> ApiMockRecord | None:
    args = call_arguments(call)
    if len(args) < 2:
        return None
    address, resolved = reader.address(args[0])
    status, shape, complete = None, (), False
    for node in walk(args[1]):
        if node.type == "call_expression" and (callee(field(node, "function"), reader.source) or [])[-1:] == ["fulfill"]:
            options = call_arguments(node)
            if options:
                pairs = object_pairs(options[0], reader.source)
                status = reader.status(options[0]) or 200
                body = pairs.get("json") or pairs.get("body")
                if body is not None:
                    shape, complete = reader.body(body)
            break
    return ApiMockRecord(method="*", address=address, status=status, shape=shape, line=reader.parsed.line(call),
                         source="page_route", resolved=resolved and complete)


def _cy_intercept(reader: _Reader, call: Any) -> ApiMockRecord | None:
    args = call_arguments(call)
    if not args:
        return None
    method, matcher, response = "*", None, None
    first = string_value(unwrap(args[0]), reader.source)
    if first is not None and first.upper() in {m.upper() for m in _HTTP_METHODS} and len(args) >= 2:
        method, matcher, response = first.upper(), args[1], args[2] if len(args) > 2 else None
    elif unwrap(args[0]) is not None and unwrap(args[0]).type == "object":
        pairs = object_pairs(args[0], reader.source)
        method = (string_value(unwrap(pairs.get("method")), reader.source) or "*").upper() if pairs.get("method") else "*"
        matcher = pairs.get("url") or pairs.get("path") or pairs.get("pathname")
        response = args[1] if len(args) > 1 else None
    else:
        matcher, response = args[0], args[1] if len(args) > 1 else None
    if response is None:      # a spy without a stubbed response fakes nothing
        return None
    address, resolved = reader.address(matcher) if matcher is not None else ("", False)
    status, shape, complete = None, (), False
    response = unwrap(response)
    if response.type == "object":
        pairs = object_pairs(response, reader.source)
        status = reader.status(response, "statusCode") or 200
        if pairs.get("fixture") is not None:
            name = string_value(unwrap(pairs["fixture"]), reader.source)
            value = _cypress_fixture(reader, name) if name else None
            if value is not None:
                built = json_shape(value)
                shape, complete = built.result(), built.complete
        elif pairs.get("body") is not None:
            shape, complete = reader.body(pairs["body"])
        else:       # cy.intercept(url, {id: 1}): the object itself is the body
            shape, complete = reader.body(response)
            status = 200
    else:
        for node in walk(response):
            if node.type == "call_expression" and (callee(field(node, "function"), reader.source) or [])[-1:] == ["reply"]:
                inner = call_arguments(node)
                if inner and unwrap(inner[0]).type == "object" and "body" in object_pairs(inner[0], reader.source):
                    status = reader.status(inner[0], "statusCode") or 200
                    shape, complete = reader.body(object_pairs(inner[0], reader.source)["body"])
                elif inner:
                    shape, complete = reader.body(inner[0])
                    status = 200
                break
    return ApiMockRecord(method=method, address=address, status=status, shape=shape, line=reader.parsed.line(call),
                         source="cy_intercept", resolved=resolved and complete)


def _cypress_fixture(reader: _Reader, name: str) -> Any:
    path = reader.module.path
    root = path[:path.index("cypress/") + len("cypress/")] if "cypress/" in path else "cypress/"
    name = name if name.endswith(".json") else name + ".json"
    return reader.json_file(root + "fixtures/" + name) if not name.startswith(".") else reader.json_file(name)


def _axios(reader: _Reader, call: Any, parts: list[str]) -> ApiMockRecord | None:
    """``mock.onGet('/orders').reply(200, body)``: the outer call is the reply."""
    function = field(call, "function")
    inner = field(function, "object") if function is not None else None
    if inner is None or inner.type != "call_expression":
        return None
    on = (callee(field(inner, "function"), reader.source) or [])[-1:]
    if not on or not on[0].startswith("on") or on[0][2:].lower() not in _HTTP_METHODS | {"any"}:
        return None
    verb = on[0][2:].upper()
    on_args = call_arguments(inner)
    address, resolved = reader.address(on_args[0]) if on_args else ("", False)
    reply = call_arguments(call)
    status = _integer(reply[0], reader.source) if reply else None
    shape, complete = reader.body(reply[1]) if len(reply) > 1 else ((), False)
    return ApiMockRecord(method="*" if verb == "ANY" else verb, address=address, status=status, shape=shape,
                         line=reader.parsed.line(call), source="axios_mock", resolved=resolved and complete)


def _resolved_value(reader: _Reader, call: Any, receiver: Any, client: str = "") -> ApiMockRecord | None:
    """``getOrders.mockResolvedValue(x)``, ``vi.mocked(getOrders)...``, ``vi.spyOn(api, 'getOrders')...``."""
    receiver = unwrap(receiver)
    if not client and receiver is not None and receiver.type == "call_expression":
        parts = callee(field(receiver, "function"), reader.source) or []
        args = call_arguments(receiver)
        if tuple(parts[-2:]) in _MOCKED_WRAPPERS and args:
            client = reader.client(args[0])
        elif tuple(parts[-2:]) in _SPIES and len(args) > 1:
            method = string_value(unwrap(args[1]), reader.source)
            owner = reader.client(args[0]) if unwrap(args[0]).type != "identifier" else ""
            imported = reader.module.imports.get(text(unwrap(args[0]), reader.source))
            if imported is not None and method:
                base = imported.path or imported.specifier
                client = f"{base}#{method}" if imported.name == "*" else f"{base}#{imported.name}.{method}"
            elif owner and method:
                client = f"{owner}.{method}"
        elif parts[-2:] in (["vi", "fn"], ["jest", "fn"]):
            return None     # vi.fn() outside a module mock factory stands for nothing the UI map knows
    elif not client:
        client = reader.client(receiver)
    if not client:
        return None
    value = call_arguments(call)
    if not value:
        return None
    shape, complete = reader.body(value[0])     # mockReturnValue(Promise.resolve(x)) unwraps to x in body()
    # axios-style clients answer {data: body}; the response body is under `data`
    if shape and all(path == "data" or path.startswith(("data.", "data[")) for path, _kind in shape):
        shape = tuple((path[5:] if path.startswith("data.") else path[4:], kind) for path, kind in shape if path != "data")
    return ApiMockRecord(method="*", address="", status=200, shape=shape, line=reader.parsed.line(call),
                         source="module_mock", resolved=complete, client=client)


def _module_factory(reader: _Reader, call: Any, out: list[ApiMockRecord], handled: set[tuple[int, int]]) -> None:
    """``vi.mock('../api', () => ({ getOrders: vi.fn().mockResolvedValue(x) }))``."""
    args = call_arguments(call)
    if len(args) < 2:
        return
    specifier = string_value(unwrap(args[0]), reader.source)
    if specifier is None:
        return
    target = next((i.path for i in reader.module.imports.values() if i.specifier == specifier and i.path), specifier)
    for node in walk(args[1]):
        if node.type != "object":
            continue
        for name, value in object_pairs(node, reader.source).items():
            for inner in walk(value):
                function = field(inner, "function") if inner.type == "call_expression" else None
                prop = field(function, "property") if function is not None and function.type == "member_expression" else None
                if prop is not None:      # vi.fn().mockResolvedValue(x): the chain starts with a call
                    if text(prop, reader.source) in _RESOLVED_SETTERS:
                        record = _resolved_value(reader, inner, None, client=f"{target}#{name}")
                        if record is not None:
                            out.append(record)
                        handled.add((inner.start_byte, inner.end_byte))
                        break
        break


def mocks_in(facts: JsFacts, module: JsModule, parsed: Parsed, root: Any, read: Reader | None) -> list[ApiMockRecord]:
    """Every API mock under ``root``, in source order."""
    reader = _Reader(facts, module, parsed, read)
    out: list[ApiMockRecord] = []
    handled: set[tuple[int, int]] = set()   # byte ranges: node wrappers are not stable objects
    for node in walk(root):
        if node.type != "call_expression" or (node.start_byte, node.end_byte) in handled:
            continue
        function = field(node, "function")
        parts = callee(function, reader.source)
        record = None
        if parts and len(parts) == 2 and parts[1] in _HTTP_METHODS:
            record = _msw(reader, node, parts)
        elif parts and tuple(parts[-2:]) in _MODULE_MOCKS:
            _module_factory(reader, node, out, handled)
        elif parts and parts[-1] == "route" and len(parts) >= 2 and parts[-2] in ("page", "context"):
            record = _page_route(reader, node)
        elif parts == ["cy", "intercept"]:
            record = _cy_intercept(reader, node)
        elif function is not None and function.type == "member_expression":
            prop = field(function, "property")
            name = text(prop, reader.source) if prop is not None else ""
            if name in _AXIOS_REPLIES:
                record = _axios(reader, node, parts or [])
            elif name in _RESOLVED_SETTERS:
                record = _resolved_value(reader, node, field(function, "object"))
        if record is not None:
            out.append(record)
    return sorted(out, key=lambda r: r.line)


def unused_fixtures(module: JsModule, used: list[ApiMockRecord], parsed: Parsed) -> list[ApiMockRecord]:
    """JSON fixtures a test file imports but no read mock uses: listed, not compared (Failure clause 7)."""
    if used:
        return []
    out = []
    for imported in module.imports.values():
        if imported.specifier.endswith(".json"):
            out.append(ApiMockRecord(method="*", address="", status=None, shape=(), line=0,
                                     source="fixture_file", resolved=False, client=imported.specifier))
    return out


__all__ = ["callee", "json_shape", "mocks_in", "normalize_address", "unused_fixtures"]
