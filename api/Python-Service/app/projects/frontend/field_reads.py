"""Which response fields front-end code reads from an HTTP request.

Spec: @.archcore/frontend-assist/response-field-reads.spec.md

A request's result is followed through the code of one file: `await`, `.then`, `.subscribe`, RxJS `pipe`,
variables, destructuring, loops, array callbacks, and indexing. Every member path read from it is recorded,
for example `items[].customer.name`. A wrapper around the body is dropped from the path: axios `data`,
Angular `HttpResponse.body`, and fetch `.json()`. Where the value escapes into code the flow cannot follow
(passed whole to a function, spread, or read with a computed key), the request is marked incomplete.
"""

from __future__ import annotations

from typing import Any, Callable

from projects.frontend.parsing import Parsed, call_arguments, call_name, field, string_value, text, walk

MAX_SEGMENTS = 8
MAX_DEPTH = 10
_PASS_THROUGH = {"parenthesized_expression", "await_expression", "non_null_expression", "as_expression",
                 "satisfies_expression", "type_assertion"}
_FUNCTIONS = {"arrow_function", "function_expression", "function", "function_declaration", "method_definition",
              "generator_function_declaration", "generator_function"}
_ELEMENT_CALLBACKS = {"map", "forEach", "filter", "find", "findLast", "some", "every", "flatMap", "findIndex"}
# RxJS operators that pass each value on unchanged.
_RX_PASS = {"filter", "take", "first", "last", "catchError", "finalize", "shareReplay", "share", "takeUntil",
            "takeWhile", "distinctUntilChanged", "debounceTime", "throttleTime", "delay", "retry", "startWith",
            "timeout", "skip", "auditTime"}
# Body wrappers: the property that holds the body, or "fetch" for a Response read with `.json()`.
# "data?" is a client known only by its name: its result may be an axios response or the body itself.
WRAPPER_DATA, WRAPPER_BODY, WRAPPER_FETCH, WRAPPER_MAYBE = "data", "body", "fetch", "data?"

Path = tuple[str, ...]
State = tuple[Path, "str | None"]


def path_text(path: Path) -> str:
    """`("items", "[]", "name")` -> `items[].name`; at most :data:`MAX_SEGMENTS` segments."""
    out = ""
    for segment in path[:MAX_SEGMENTS]:
        out += "[]" if segment == "[]" else (("." if out else "") + segment)
    return out


def _same(a: Any, b: Any) -> bool:
    return a is not None and b is not None and a.id == b.id


def _leaks(path: Path) -> bool:
    """Passing this value on lets the callee read fields of it: the whole body, or a whole element."""
    return not path or path[-1] == "[]"


class FieldFlow:
    """Follows one request's result through one parsed block and reports what it reads.

    ``record(path, node)`` receives each read; ``incomplete()`` is called when the value escapes;
    ``returned(function, state)`` receives the value a function returns, so callers can be followed too.
    """

    def __init__(self, parsed: Parsed, record: Callable[[Path, Any], None], incomplete: Callable[[], None],
                 returned: Callable[[Any, State], None] | None = None,
                 assigned: Callable[[str, State], None] | None = None) -> None:
        self.parsed, self.source = parsed, parsed.source
        self._record, self.incomplete = record, incomplete
        self.returned = returned or (lambda function, state: None)
        self.assigned = assigned or (lambda name, state: None)
        self.seen: set[tuple[int, Path, str | None]] = set()
        self.callbacks: dict[int, list[State]] = {}

    # ── reading ──────────────────────────────────────────────────────────────

    def read(self, path: Path, node: Any) -> None:
        if path:
            self._record(path[:MAX_SEGMENTS], node)

    def follow(self, node: Any, path: Path = (), wrapper: str | None = None, depth: int = 0) -> None:
        """Follow the value of expression ``node`` upward through the code that uses it."""
        key = (node.id, path, wrapper)
        if depth > MAX_DEPTH or key in self.seen:
            return
        self.seen.add(key)
        current = node
        while True:
            parent = current.parent
            if parent is None:
                return
            kind = parent.type
            if kind in _PASS_THROUGH:
                current = parent
                continue
            if kind == "member_expression" and _same(field(parent, "object"), current):
                prop = text(field(parent, "property"), self.source)
                outer = parent.parent
                if outer is not None and outer.type == "call_expression" and _same(field(outer, "function"), parent):
                    self._method(outer, prop, path, wrapper, depth)
                    return
                if wrapper == WRAPPER_MAYBE:
                    wrapper = None
                    if prop == "data":
                        current = parent
                        continue
                if wrapper in (WRAPPER_DATA, WRAPPER_BODY):
                    if prop != wrapper:
                        return                                  # `status`, `headers`: not the body
                    wrapper = None
                    current = parent
                    continue
                if wrapper == WRAPPER_FETCH:
                    return                                      # `ok`, `status` of a fetch Response
                if prop == "length":
                    self.read(path, parent)
                    return
                path = path + (prop,)
                current = parent
                continue
            if kind == "subscript_expression" and _same(field(parent, "object"), current):
                if wrapper == WRAPPER_MAYBE:
                    wrapper = None
                if wrapper:
                    return
                index = field(parent, "index")
                name = string_value(index, self.source) if index is not None else None
                if index is not None and index.type == "number":
                    path = path + ("[]",)
                elif name:
                    path = path + (name,)
                else:                                           # `body[key]`: any field
                    self.read(path, parent)
                    self.incomplete()
                    return
                current = parent
                continue
            if kind == "variable_declarator" and _same(field(parent, "value"), current):
                self.read(path, parent)
                self._bind(field(parent, "name"), path, wrapper, parent, depth)
                return
            if kind == "assignment_expression" and _same(field(parent, "right"), current):
                self.read(path, parent)
                left = field(parent, "left")
                if left is not None and left.type == "identifier":
                    self._bind(left, path, wrapper, parent, depth)
                elif left is not None and left.type == "member_expression" and field(left, "object") is not None \
                        and field(left, "object").type == "this":
                    self._bind_field(text(field(left, "property"), self.source), path, wrapper, parent, depth)
                elif left is not None and left.type == "member_expression" \
                        and text(field(left, "property"), self.source) == "value" \
                        and field(left, "object") is not None and field(left, "object").type == "identifier":
                    self._bind_ref(text(field(left, "object"), self.source), path, wrapper, parent, depth)
                elif _leaks(path) or wrapper:
                    self.incomplete()
                return
            if kind == "for_in_statement" and _same(field(parent, "right"), current):
                if not wrapper:
                    self.read(path, parent)
                    self._bind(field(parent, "left"), path + ("[]",), None, parent, depth, scope=field(parent, "body"))
                return
            if kind == "return_statement" or (kind == "arrow_function" and _same(field(parent, "body"), current)):
                function = parent if kind == "arrow_function" else self._function_of(parent)
                if function is not None:
                    self.read(path, parent)                     # returning a field reads it
                    if function.id in self.callbacks:
                        self.callbacks[function.id].append((path, wrapper))
                    else:
                        self.returned(function, (path, wrapper))
                return
            if kind == "expression_statement":
                return
            if kind in ("arguments", "spread_element", "array", "pair", "shorthand_property_identifier"):
                self.read(path, parent)
                if wrapper or _leaks(path):
                    self.incomplete()
                return
            self.read(path, parent)                             # compared, printed, rendered: the value is read
            return

    def _method(self, call: Any, prop: str, path: Path, wrapper: str | None, depth: int) -> None:
        """A method called on the value: promise and observable steps, array callbacks, or a plain method."""
        arguments = call_arguments(call)
        first = arguments[0] if arguments else None
        if prop == "json" and wrapper == WRAPPER_FETCH:
            self.follow(call, path, None, depth + 1)
        elif prop == "then":
            result = self._callback(first, path, wrapper, depth)
            if result is not None:
                self.follow(call, *result, depth + 1)
        elif prop in ("catch", "finally"):
            self.follow(call, path, wrapper, depth + 1)
        elif prop == "subscribe":
            if first is not None and first.type == "object":
                first = next((field(pair, "value") for pair in first.named_children
                              if pair.type == "pair" and text(field(pair, "key"), self.source) == "next"),
                             next((item for item in first.named_children if item.type == "method_definition"
                                   and text(field(item, "name"), self.source) == "next"), None))
            self._callback(first, path, wrapper, depth)
        elif prop == "pipe":
            state: State | None = (path, wrapper)
            for operator in arguments:
                if state is None:
                    break
                if operator.type != "call_expression":
                    state = None
                    self.incomplete()
                    break
                _target, name = call_name(operator, self.source)
                inner = call_arguments(operator)
                if name == "tap":
                    self._callback(inner[0] if inner else None, *state, depth)
                elif name == "map":
                    state = self._callback(inner[0] if inner else None, *state, depth)
                elif name not in _RX_PASS:
                    state = None
                    self.incomplete()
            if state is not None:
                self.follow(call, *state, depth + 1)
        elif prop in _ELEMENT_CALLBACKS and not wrapper:
            self.read(path, call)
            element = path + ("[]",)
            result = self._callback(first, element, None, depth)
            if prop == "filter":
                self.follow(call, path, None, depth + 1)
            elif prop in ("find", "findLast"):
                self.follow(call, element, None, depth + 1)
            elif prop in ("map", "flatMap") and result is not None:
                self.follow(call, *result, depth + 1)
        elif not wrapper:
            self.read(path, call)                               # `items.slice()`, `name.toUpperCase()`

    def _callback(self, function: Any, path: Path, wrapper: str | None, depth: int) -> State | None:
        """Bind a callback's first parameter to the value; return the state of the value it returns."""
        if function is None:
            return None
        if function.type not in ("arrow_function", "function_expression", "function"):
            if function.type in ("identifier", "member_expression") and (wrapper or _leaks(path)):
                self.incomplete()                               # a named function receives the value
            return None
        parameter = field(function, "parameter")
        if parameter is None:
            parameters = field(function, "parameters")
            first = next(iter(parameters.named_children), None) if parameters is not None else None
            parameter = field(first, "pattern") if first is not None and first.type in (
                "required_parameter", "optional_parameter") else first
        if parameter is None:
            return None
        self.callbacks[function.id] = []
        self._bind(parameter, path, wrapper, function, depth, scope=field(function, "body"))
        body = field(function, "body")
        if body is not None and body.type != "statement_block" and parameter.type == "identifier" \
                and text(body, self.source) == text(parameter, self.source):
            self.callbacks[function.id].append((path, wrapper))  # `x => x`
        results = self.callbacks.pop(function.id)
        return results[0] if results else None

    # ── names the value is bound to ──────────────────────────────────────────

    def _bind(self, pattern: Any, path: Path, wrapper: str | None, declaration: Any, depth: int,
              scope: Any = None) -> None:
        if pattern is None:
            return
        scope = scope if scope is not None else self._scope_of(declaration)
        if pattern.type == "identifier":
            self._bind_name(text(pattern, self.source), path, wrapper, scope, pattern.end_byte, depth)
        elif pattern.type == "object_pattern":
            for item in pattern.named_children:
                if item.type == "rest_pattern":
                    self.incomplete()
                    continue
                if item.type == "shorthand_property_identifier_pattern":
                    key, target = text(item, self.source), None
                elif item.type == "pair_pattern":
                    key_node = field(item, "key")
                    key = string_value(key_node, self.source) or text(key_node, self.source)
                    target = field(item, "value")
                elif item.type == "object_assignment_pattern":
                    left = field(item, "left")
                    key, target = (text(left, self.source), None) if left is not None else ("", None)
                else:
                    continue
                if wrapper == WRAPPER_MAYBE and key == "data":
                    sub_path, sub_wrapper = path, None
                elif wrapper and wrapper != WRAPPER_MAYBE:
                    if key != wrapper:
                        continue                                # `{ status }` of a response
                    sub_path, sub_wrapper = path, None
                else:
                    sub_path, sub_wrapper = path + (key,), None
                    self.read(sub_path, item)
                if target is None:
                    self._bind_name(key, sub_path, sub_wrapper, scope, item.end_byte, depth)
                else:
                    self._bind(target, sub_path, sub_wrapper, declaration, depth, scope=scope)
        elif pattern.type == "array_pattern":
            for item in pattern.named_children:
                if item.type in ("identifier", "object_pattern", "array_pattern") and not wrapper:
                    self._bind(item, path + ("[]",), None, declaration, depth, scope=scope)
        elif pattern.type in ("lexical_declaration", "variable_declaration"):  # `for (const x of ...)`
            declarator = next((c for c in pattern.named_children if c.type == "variable_declarator"), None)
            if declarator is not None:
                self._bind(field(declarator, "name"), path, wrapper, declaration, depth, scope=scope)

    def _bind_name(self, name: str, path: Path, wrapper: str | None, scope: Any, after: int, depth: int) -> None:
        if scope is None:
            return
        for node in walk(scope):
            if node.start_byte < after or text(node, self.source) != name:
                continue
            if node.type == "identifier":
                parent = node.parent
                if parent is not None and (parent.type in ("required_parameter", "optional_parameter")
                                           or (parent.type == "variable_declarator" and _same(field(parent, "name"), node))):
                    continue
                self.follow(node, path, wrapper, depth + 1)
            elif node.type == "shorthand_property_identifier":  # `{ items }`: passed on inside an object
                self.read(path, node)
                if wrapper or _leaks(path):
                    self.incomplete()

    def _bind_field(self, name: str, path: Path, wrapper: str | None, assignment: Any, depth: int) -> None:
        """`this.orders = value`: every `this.orders` read in the class (or the options object) reads it."""
        self.assigned(name, (path, wrapper))
        scope = assignment
        while scope.parent is not None and scope.type not in ("class_body", "object", "program"):
            scope = scope.parent
        for node in walk(scope):
            if node.type == "member_expression" and field(node, "object") is not None \
                    and field(node, "object").type == "this" and text(field(node, "property"), self.source) == name:
                parent = node.parent
                if parent is not None and parent.type == "assignment_expression" and _same(field(parent, "left"), node):
                    continue
                self.follow(node, path, wrapper, depth + 1)

    def _bind_ref(self, name: str, path: Path, wrapper: str | None, assignment: Any, depth: int) -> None:
        """Vue `orders.value = value`: every `orders.value` read in the file reads it."""
        self.assigned(name, (path, wrapper))
        for node in walk(self.parsed.root):
            if node.type == "member_expression" and text(field(node, "property"), self.source) == "value" \
                    and field(node, "object") is not None and text(field(node, "object"), self.source) == name:
                parent = node.parent
                if parent is not None and parent.type == "assignment_expression" and _same(field(parent, "left"), node):
                    continue
                self.follow(node, path, wrapper, depth + 1)

    @staticmethod
    def _scope_of(node: Any) -> Any:
        scope = node
        while scope.parent is not None and scope.type not in ("statement_block", "program", "class_body"):
            scope = scope.parent
        return scope

    @staticmethod
    def _function_of(node: Any) -> Any:
        current = node.parent
        while current is not None and current.type not in _FUNCTIONS:
            current = current.parent
        return current


def wrapper_of(call: dict[str, Any], angular_client: bool) -> str | None:
    """The body wrapper of a request's result, from how it was made."""
    client = call.get("client") or ""
    if client in ("fetch", "ky"):
        return WRAPPER_FETCH
    if client in ("$fetch", "ofetch", "useFetch", "useLazyFetch") or angular_client:
        return None
    if client == "RequestBuilder":
        return WRAPPER_BODY                                     # ng-openapi-gen: `HttpResponse.body`
    return WRAPPER_DATA if call.get("origin") == "import" else WRAPPER_MAYBE
