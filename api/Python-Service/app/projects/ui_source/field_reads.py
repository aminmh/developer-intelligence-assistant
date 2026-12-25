"""Which response fields front-end code reads from an HTTP request.

Spec: @.archcore/frontend-assist/response-field-reads.spec.md

A request's result is followed through code: `await`, `.then`, `.subscribe`, RxJS `pipe`, variables,
destructuring, loops, array callbacks, and indexing. Every member path read from it is recorded, for example
`items[].customer.name`. Wrappers around the body are dropped from the path: axios `data`, Angular
`HttpResponse.body`, fetch `.json()`, and the `data` of a React Query or SWR hook. Where the value escapes into
code the flow cannot follow (passed whole to a function, spread, or read with a computed key), the request is
marked incomplete. A value a function returns is handed to ``returned`` so its callers can be followed too.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from projects.ui_source.parsing import Parsed, call_arguments, call_name, field, string_value, text, walk

MAX_SEGMENTS = 8
MAX_DEPTH = 12
_PASS_THROUGH = {"parenthesized_expression", "await_expression", "non_null_expression", "as_expression",
                 "satisfies_expression", "type_assertion"}
_FUNCTIONS = {"arrow_function", "function_expression", "function", "function_declaration", "method_definition",
              "generator_function_declaration", "generator_function"}
_ELEMENT_CALLBACKS = {"map", "forEach", "filter", "find", "findLast", "some", "every", "flatMap", "findIndex"}
# RxJS operators that pass each value on unchanged.
_RX_PASS = {"filter", "take", "first", "last", "catchError", "finalize", "shareReplay", "share", "takeUntil",
            "takeWhile", "distinctUntilChanged", "debounceTime", "throttleTime", "delay", "retry", "startWith",
            "timeout", "skip", "auditTime"}
# Calls whose result has the fields of their first argument: model converters and clones.
_SAME_FIELDS = {"deserialize", "deserializeObject", "plainToInstance", "plainToClass", "structuredClone", "cloneDeep",
                "freeze", "toRaw", "markRaw", "reactive", "readonly"}
# Hooks whose `data` holds what their fetch function returns.
_QUERY_HOOKS = {"useQuery", "useSuspenseQuery", "useInfiniteQuery", "createQuery", "useSWR", "useSWRImmutable",
                "useAsyncData", "useLazyAsyncData"}
_QUERY_FUNCTION_KEYS = {"queryFn", "fetcher"}

# Body wrappers. A wrapper is a chain of these, outermost first, joined with ">": `data>data` is a React Query
# hook whose fetch function returned a whole axios response.
WRAPPER_DATA, WRAPPER_BODY, WRAPPER_FETCH, WRAPPER_MAYBE = "data", "body", "fetch", "data?"
# The array a `.map(...)` returns: its element is the value the callback returned, not one more level down.
_MAPPED = "@map"

Path = tuple[str, ...]
State = tuple[Path, "str | None"]


def path_text(path: Path) -> str:
    """`("items", "[]", "name")` -> `items[].name`; at most :data:`MAX_SEGMENTS` segments."""
    out = ""
    for segment in _clean(path)[:MAX_SEGMENTS]:
        out += "[]" if segment == "[]" else (("." if out else "") + segment)
    return out


def _clean(path: Path) -> Path:
    return path[:-1] if path and path[-1] == _MAPPED else path


def _element(path: Path) -> Path:
    return path[:-1] if path and path[-1] == _MAPPED else path + ("[]",)


def _leaks(path: Path) -> bool:
    """Passing this value on lets the callee read fields of it: the whole body, or a whole element."""
    path = _clean(path)
    return not path or path[-1] == "[]"


def _head(wrapper: str | None) -> str | None:
    return wrapper.split(">", 1)[0] if wrapper else None


def _rest(wrapper: str | None) -> str | None:
    return wrapper.split(">", 1)[1] if wrapper and ">" in wrapper else None


def wrap(outer: str, inner: str | None) -> str:
    return outer + (">" + inner if inner else "")


def _same(a: Any, b: Any) -> bool:
    return a is not None and b is not None and a.id == b.id


class FieldFlow:
    """Follows one request's result through one parsed block and reports what it reads.

    ``record(path, node)`` receives each read; ``incomplete()`` is called when the value escapes;
    ``returned(function, state)`` receives the value a function returns; ``assigned(name, state)`` receives a
    component property set from it (`this.orders = ...`), for template reads.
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

    def read(self, path: Path, node: Any) -> None:
        path = _clean(path)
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
                head = _head(wrapper)
                if head == WRAPPER_MAYBE:
                    wrapper = _rest(wrapper)
                    if prop == "data":
                        current = parent
                        continue
                    head = _head(wrapper)
                if head in (WRAPPER_DATA, WRAPPER_BODY):
                    if prop != head:
                        return                                  # `status`, `isLoading`: not the body
                    wrapper = _rest(wrapper)
                    current = parent
                    continue
                if head == WRAPPER_FETCH:
                    return                                      # `ok`, `status` of a fetch Response
                if prop == "length":
                    self.read(path, parent)
                    return
                path = _clean(path) + (prop,)
                current = parent
                continue
            if kind == "subscript_expression" and _same(field(parent, "object"), current):
                if _head(wrapper) == WRAPPER_MAYBE:
                    wrapper = _rest(wrapper)
                if wrapper:
                    return
                index = field(parent, "index")
                name = string_value(index, self.source) if index is not None else None
                if index is not None and index.type == "number":
                    path = _element(path)
                elif name:
                    path = _clean(path) + (name,)
                else:                                           # `body[key]`: any field
                    self.read(path, parent)
                    self.incomplete()
                    return
                current = parent
                continue
            if kind in ("assignment_expression", "augmented_assignment_expression") \
                    and _same(field(parent, "left"), current):
                return                                          # `order.status = ...` writes, it does not read
            if kind == "variable_declarator" and _same(field(parent, "value"), current):
                self.read(path, parent)
                self._bind(field(parent, "name"), path, wrapper, parent, depth)
                return
            if kind == "assignment_expression" and _same(field(parent, "right"), current):
                self.read(path, parent)
                self._assign(field(parent, "left"), path, wrapper, parent, depth)
                return
            if kind == "for_in_statement" and _same(field(parent, "right"), current):
                if not wrapper:
                    self.read(path, parent)
                    self._bind(field(parent, "left"), _element(path), None, parent, depth, scope=field(parent, "body"))
                return
            if kind == "return_statement" or (kind == "arrow_function" and _same(field(parent, "body"), current)):
                function = parent if kind == "arrow_function" else self._function_of(parent)
                if function is not None:
                    self._return(function, path, wrapper, depth)
                return
            if kind == "arguments":
                call = parent.parent
                arguments = call_arguments(call) if call is not None else []
                _target, name = call_name(call, self.source) if call is not None else ("", "")
                if name in _SAME_FIELDS and arguments and _same(arguments[0], current):
                    self.follow(call, path, wrapper, depth + 1)
                    return
                self.read(path, parent)
                if wrapper or _leaks(path):
                    self.incomplete()
                return
            if kind == "pair" and self._is_cloned_body(parent):
                return                                          # `response.clone({ body: converted })`
            if kind in ("spread_element", "array", "pair", "shorthand_property_identifier"):
                self.read(path, parent)
                if wrapper or _leaks(path):
                    self.incomplete()
                return
            if kind == "expression_statement":
                return
            self.read(path, parent)                             # compared, printed, rendered: the value is read
            return

    def _return(self, function: Any, path: Path, wrapper: str | None, depth: int) -> None:
        self.read(path, function)                               # returning a field reads it
        if function.id in self.callbacks:
            self.callbacks[function.id].append((path, wrapper))
            return
        hook = self._query_hook(function)
        if hook is not None:                                    # `useQuery({ queryFn: () => fetchOrders() })`
            self.follow(hook, path, wrap(WRAPPER_DATA, wrapper), depth + 1)
            return
        self.returned(function, (path, wrapper))

    def _query_hook(self, function: Any) -> Any:
        parent = function.parent
        if parent is not None and parent.type == "pair" and text(field(parent, "key"), self.source) in _QUERY_FUNCTION_KEYS:
            parent = parent.parent.parent if parent.parent is not None else None    # object -> arguments
        if parent is None or parent.type != "arguments" or parent.parent is None:
            return None
        call = parent.parent
        return call if call.type == "call_expression" and call_name(call, self.source)[1] in _QUERY_HOOKS else None

    def _is_cloned_body(self, pair: Any) -> bool:
        if text(field(pair, "key"), self.source) != "body":
            return False
        arguments = pair.parent.parent if pair.parent is not None else None
        call = arguments.parent if arguments is not None and arguments.type == "arguments" else None
        return call is not None and call.type == "call_expression" and call_name(call, self.source)[1] == "clone"

    def _assign(self, left: Any, path: Path, wrapper: str | None, assignment: Any, depth: int) -> None:
        if left is None:
            return
        if left.type == "identifier":
            self.assigned(text(left, self.source), (path, wrapper))     # a component variable a template may read
            self._bind(left, path, wrapper, assignment, depth)
        elif left.type == "member_expression" and field(left, "object") is not None \
                and field(left, "object").type == "this":
            self._bind_field(text(field(left, "property"), self.source), path, wrapper, assignment, depth)
        elif left.type == "member_expression" and text(field(left, "property"), self.source) == "value" \
                and field(left, "object") is not None and field(left, "object").type == "identifier":
            self._bind_ref(text(field(left, "object"), self.source), path, wrapper, depth)
        elif wrapper or _leaks(path):
            self.incomplete()

    def _method(self, call: Any, prop: str, path: Path, wrapper: str | None, depth: int) -> None:
        """A method called on the value: promise and observable steps, array callbacks, or a plain method."""
        arguments = call_arguments(call)
        first = arguments[0] if arguments else None
        head = _head(wrapper)
        if prop == "json" and head == WRAPPER_FETCH:
            self.follow(call, path, _rest(wrapper), depth + 1)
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
        elif prop in _ELEMENT_CALLBACKS and (not wrapper or head == WRAPPER_MAYBE):
            self.read(path, call)
            element = _element(path)
            result = self._callback(first, element, None, depth)
            if prop == "filter":
                self.follow(call, path, None, depth + 1)
            elif prop in ("find", "findLast"):
                self.follow(call, element, None, depth + 1)
            elif prop in ("map", "flatMap") and result is not None:
                self.follow(call, result[0] + (_MAPPED,), None, depth + 1)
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
            if scope.type == "program":                         # a top-level `<script setup>` name: templates read it
                self.assigned(text(pattern, self.source), (path, wrapper))
            self._bind_name(text(pattern, self.source), path, wrapper, scope, pattern.end_byte, depth)
        elif pattern.type == "object_pattern":
            head = _head(wrapper)
            for item in pattern.named_children:
                if item.type == "rest_pattern":
                    if not wrapper or head == WRAPPER_MAYBE:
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
                if head == WRAPPER_MAYBE and key == "data":
                    sub_path, sub_wrapper = path, _rest(wrapper)
                elif wrapper and head != WRAPPER_MAYBE:
                    if key != head:
                        continue                                # `{ status }`, `{ isLoading }`
                    sub_path, sub_wrapper = path, _rest(wrapper)
                else:
                    sub_path, sub_wrapper = _clean(path) + (key,), None
                    self.read(sub_path, item)
                if target is None:
                    self._bind_name(key, sub_path, sub_wrapper, scope, item.end_byte, depth)
                else:
                    self._bind(target, sub_path, sub_wrapper, declaration, depth, scope=scope)
        elif pattern.type == "array_pattern":
            for item in pattern.named_children:
                if item.type in ("identifier", "object_pattern", "array_pattern") and not wrapper:
                    self._bind(item, _element(path), None, declaration, depth, scope=scope)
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
                                           or (parent.type == "variable_declarator" and _same(field(parent, "name"), node))
                                           or (parent.type == "assignment_expression" and _same(field(parent, "left"), node))):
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

    def _bind_ref(self, name: str, path: Path, wrapper: str | None, depth: int) -> None:
        """Vue `orders.value = value`: every `orders.value` read in the block reads it."""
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


def function_key(function: Any, source: bytes) -> tuple[str, str | None] | None:
    """(owner, member) naming a function the way callers name it: `getOrders`, `OrdersService.list`,
    `ordersApi.list`. None for a function nested in other code, which callers cannot name."""
    def top_level(node: Any) -> bool:
        while node is not None and node.type in ("lexical_declaration", "variable_declaration", "export_statement",
                                                  "variable_declarator"):
            node = node.parent
        return node is not None and node.type == "program"

    def class_name(node: Any) -> str | None:
        while node is not None and node.type not in ("class_declaration", "abstract_class_declaration", "class"):
            node = node.parent
        name = field(node, "name") if node is not None else None
        return text(name, source) if name is not None else None

    parent = function.parent
    if function.type == "method_definition":
        name = text(field(function, "name"), source)
        if parent is not None and parent.type == "class_body":
            owner = class_name(parent)
            return (owner, name) if owner else None
        if parent is not None and parent.type == "object" and parent.parent is not None \
                and parent.parent.type == "variable_declarator" and top_level(parent.parent):
            return text(field(parent.parent, "name"), source), name
        return None
    if function.type in ("function_declaration", "generator_function_declaration"):
        name = field(function, "name")
        return (text(name, source), None) if name is not None and top_level(function.parent) else None
    if parent is None:
        return None
    if parent.type == "variable_declarator" and top_level(parent):
        return text(field(parent, "name"), source), None
    if parent.type == "public_field_definition" and parent.parent is not None and parent.parent.type == "class_body":
        owner = class_name(parent.parent)
        return (owner, text(field(parent, "name"), source)) if owner else None
    if parent.type == "pair" and parent.parent is not None and parent.parent.type == "object" \
            and parent.parent.parent is not None and parent.parent.parent.type == "variable_declarator" \
            and top_level(parent.parent.parent):
        return text(field(parent.parent.parent, "name"), source), text(field(parent, "key"), source)
    return None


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


# ── types and templates ──────────────────────────────────────────────────────

_TYPE_NAME = re.compile(r"^[A-Za-z_$][\w$.]*$")


def response_type(call: Any, source: bytes) -> tuple[str | None, bool]:
    """The type named by a request's generic argument, `get<User>` or `get<User[]>`, and whether it is an array."""
    arguments = next((child for child in call.children if child.type == "type_arguments"), None)
    if arguments is None:
        return None, False
    name = text(arguments, source).strip()[1:-1].strip()
    array = False
    if name.endswith("[]"):
        name, array = name[:-2].strip(), True
    elif name.startswith(("Array<", "ReadonlyArray<")) and name.endswith(">"):
        name, array = name[name.index("<") + 1:-1].strip(), True
    return (name, array) if _TYPE_NAME.match(name) else (None, False)


def type_shape(annotation: str, name: str, response_array: bool) -> Path | None:
    """Where a value annotated ``annotation`` sits in a response of type ``name``: the root, an element, or
    the whole array; None when the annotation is another type."""
    kind = annotation.lstrip(":").strip()
    kind = re.sub(r"\s*\|\s*(null|undefined)\b", "", kind).strip()
    single = kind == name
    many = kind in (f"{name}[]", f"Array<{name}>", f"ReadonlyArray<{name}>")
    if response_array:
        return ("[]",) if single else (() if many else None)
    return () if single else None


_CHAIN = r"((?:\s*\??\.\s*[A-Za-z_$][\w$]*|\[\s*\d+\s*\])*)"
_SEGMENT = re.compile(r"\.\s*([A-Za-z_$][\w$]*)|\[\s*\d+\s*\]")


def _apply(path: Path, wrapper: str | None, segments: list[str]) -> Path | None:
    """The response path a template chain reaches from a value at ``path`` wrapped in ``wrapper``."""
    segments = list(segments)
    for head in (wrapper.split(">") if wrapper else []):
        if head == WRAPPER_MAYBE:
            if segments and segments[0] == "data":
                segments.pop(0)
            continue
        if head == WRAPPER_FETCH or not segments or segments[0] != head:
            return None
        segments.pop(0)
    for segment in segments:
        if segment == "length":
            break
        path = _element(path) if segment == "[]" else _clean(path) + (segment,)
    return path


def template_reads(markup: str, name: str, state: State, record: Callable[[Path, int], None], depth: int = 0) -> None:
    """Reads of ``name`` in an Angular or Vue template, and of the aliases its `*ngFor` or `v-for` loops bind.
    ``record`` receives each path with its offset in ``markup``."""
    if depth > 3:
        return
    path, wrapper = state
    escaped = re.escape(name)
    if depth == 0:                                              # `'client.profile.title' | translate` is a string
        markup = re.sub(r"'[^'\n]*'|`[^`]*`", lambda m: re.sub(r"[^\n]", " ", m.group(0)), markup)
    for match in re.finditer(rf"(?<![\w$.]){escaped}(?![\w$]){_CHAIN}", markup):
        segments = ["[]" if part is None or not part.strip() else part
                    for part in (m.group(1) for m in _SEGMENT.finditer(match.group(1)))]
        if segments and markup[match.end():match.end() + 1] == "(":
            segments = segments[:-1]                            # `name.toLowerCase()`: a method, not a field
        reached = _apply(path, wrapper, segments)
        reached = _clean(reached) if reached is not None else ()
        while reached and reached[-1] == "[]":                  # a whole element: it reads the array
            reached = reached[:-1]
        if reached:
            record(reached[:MAX_SEGMENTS], match.start())
    loop = rf"(?:let\s+([A-Za-z_$][\w$]*)\s+of|\(?\s*([A-Za-z_$][\w$]*)\s*(?:,\s*[A-Za-z_$][\w$]*\s*)*\)?\s+(?:in|of))\s+{escaped}(?![\w$]){_CHAIN}"
    each = rf"\{{#each\s+{escaped}(?![\w$]){_CHAIN}\s+as\s+([A-Za-z_$][\w$]*)"     # Svelte `{#each items as item}`
    loops = [(m.group(1) or m.group(2), m.group(3)) for m in re.finditer(loop, markup)]
    loops += [(m.group(2), m.group(1)) for m in re.finditer(each, markup)]
    for alias, chain in loops:
        segments = ["[]" if part is None else part for part in (m.group(1) for m in _SEGMENT.finditer(chain))]
        base = _apply(path, wrapper, segments)
        if alias and alias != name and base is not None:
            template_reads(markup, alias, (_element(base), None), record, depth + 1)
