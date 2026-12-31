"""Go design metrics (profile ``go-1``) and call facts from the Tree-sitter Go syntax tree.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 25-27 and 32-33. Tree-sitter
reads one file at a time (syntax tier): names are resolved through the file's imports, struct
fields and parameter types only, and ``resolved_types`` is not supplied, so the concrete-dependency
and unsupported-override rules are unavailable for Go.

Profile ``go-1``:

- units: named types (structs and other non-interface types) with their methods, which are the
  ``func (r T) Name()`` declarations with that receiver type; ``interface`` types are interfaces.
- ``cyclomatic``: 1 + ``if`` (an ``else if`` is its own ``if``), ``for``, each non-default
  ``case`` of an expression, type or ``select`` switch, and each ``&&`` / ``||``.
- ``max_nesting``: ``if`` (an ``else if`` stays at its ``if``'s depth), ``for``, expression,
  type and ``select`` switches.
- ``type_checks``: type switches and type assertions (``x.(T)``).
- ``reads_properties`` / ``writes_properties``: fields read or written through the method's
  receiver (``r.limit``, ``r.limit++``); calls through the receiver are not reads.
- ``instantiates``: composite literals of named types (``&http.Client{}``) and Go's constructor
  conventions: package functions named ``New…``, ``Open…``, ``Dial…`` or ``Connect…``
  (``sql.Open``, ``redis.NewClient``), resolved through the imports (``database/sql.Open``).
- ``param_count``: declared parameters (``a, b int`` counts two), without the receiver.
- ``constructor_dependencies``: a struct's fields of named, non-builtin types (``db *sql.DB``),
  since Go has no constructors and a struct's dependencies are its fields.
- ``throws``: not supplied; Go returns errors instead of throwing.
Function literals inside a function count toward it; nested named functions do not exist in Go.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

METRIC_SCHEMA = "code-metrics-1"
METRIC_PROFILE = "go-1"
METRIC_FIELDS = ("cyclomatic", "max_nesting", "param_count", "reads_properties", "writes_properties",
                 "type_checks", "instantiates", "constructor_dependencies", "loc")
FACTS_SCHEMA = "go-facts-1"
MAX_SITES_PER_FILE = 3000
_BUILTIN_TYPES = frozenset({"bool", "byte", "complex64", "complex128", "error", "float32", "float64", "int", "int8",
                            "int16", "int32", "int64", "rune", "string", "uint", "uint8", "uint16", "uint32", "uint64",
                            "uintptr", "any"})
_CONSTRUCTOR_PREFIXES = ("New", "Open", "Dial", "Connect")
_BRANCHES = frozenset({"if_statement", "for_statement", "expression_case", "type_case", "communication_case"})
_NESTING = frozenset({"for_statement", "expression_switch_statement", "type_switch_statement", "select_statement"})


def _text(node: Any, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace") if node is not None else ""


def _field(node: Any, name: str) -> Any:
    try:
        return node.child_by_field_name(name) if node is not None else None
    except (AttributeError, TypeError):
        return None


def _walk(node: Any):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


@dataclass
class FileInfo:
    """What one Go file declares: import aliases and, per struct, its field types."""

    imports: dict[str, str] = field(default_factory=dict)          # alias -> import path
    fields: dict[str, dict[str, str]] = field(default_factory=dict)  # type fqn -> field -> resolved type


def imports_of(root: Any, source: bytes) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for spec in (n for n in _walk(root) if n.type == "import_spec"):
        path = _text(_field(spec, "path"), source).strip('"`')
        name = _field(spec, "name")
        alias = _text(name, source) if name is not None else path.rsplit("/", 1)[-1]
        if alias.startswith("v") and alias[1:].isdigit() and "/" in path:   # gopkg/v9 -> the segment before
            alias = path.rsplit("/", 2)[-2]
        if alias not in ("_", "."):
            aliases[alias] = path
    return aliases


def type_name(node: Any, source: bytes, imports: dict[str, str], namespace: str) -> str | None:
    """A declared type, resolved: ``*sql.DB`` -> ``database/sql.DB``; local ``Repo`` -> ``<namespace>\\Repo``."""
    while node is not None and node.type in ("pointer_type", "parenthesized_type", "slice_type", "array_type"):
        node = _field(node, "element") or (node.named_children[-1] if node.named_children else None)
    if node is None:
        return None
    if node.type == "generic_type":
        node = _field(node, "type") or (node.named_children[0] if node.named_children else None)
    if node is not None and node.type == "qualified_type":
        package = _text(_field(node, "package"), source)
        name = _text(_field(node, "name"), source)
        return f"{imports.get(package, package)}.{name}" if name else None
    if node is not None and node.type == "type_identifier":
        name = _text(node, source)
        return None if name in _BUILTIN_TYPES else (f"{namespace}\\{name}" if namespace else name)
    return None


def struct_fields(spec: Any, source: bytes, imports: dict[str, str], namespace: str) -> dict[str, str]:
    """Field name -> resolved named type for a struct ``type_spec`` (embedded fields use the type's name)."""
    out: dict[str, str] = {}
    body = _field(spec, "type")
    if body is None or body.type != "struct_type":
        return out
    for declaration in (n for n in _walk(body) if n.type == "field_declaration"):
        resolved = type_name(_field(declaration, "type"), source, imports, namespace)
        if not resolved:
            continue
        names = [child for child in declaration.named_children if child.type == "field_identifier"]
        for name in names or [None]:
            key = _text(name, source) if name is not None else resolved.rsplit(".", 1)[-1].rsplit("\\", 1)[-1]
            out[key] = resolved
    return out


def node_type(spec: Any) -> str:
    body = _field(spec, "type")
    return "interface" if body is not None and body.type == "interface_type" else "class"


def _parameters(node: Any, source: bytes, imports: dict[str, str], namespace: str) -> tuple[int, dict[str, str]]:
    """(parameter count, name -> resolved named type)."""
    count, types = 0, {}
    params = _field(node, "parameters")
    for declaration in (params.named_children if params is not None else []):
        if declaration.type not in ("parameter_declaration", "variadic_parameter_declaration"):
            continue
        names = [child for child in declaration.named_children if child.type == "identifier"]
        count += max(1, len(names))
        resolved = type_name(_field(declaration, "type"), source, imports, namespace)
        for name in names:
            if resolved:
                types[_text(name, source)] = resolved
    return count, types


def _receiver(node: Any, source: bytes) -> str | None:
    receiver = _field(node, "receiver")
    declaration = next((c for c in receiver.named_children if c.type == "parameter_declaration"), None) if receiver else None
    name = _field(declaration, "name") if declaration is not None else None
    return _text(name, source) if name is not None else None


def _nesting(node: Any, depth: int = 0) -> int:
    """Deepest control-flow nesting among ``node``'s statements, starting at ``depth``."""
    return max([depth, *(_statement_nesting(child, depth) for child in node.named_children)])


def _statement_nesting(node: Any, depth: int) -> int:
    if node.type == "if_statement":
        deepest = depth + 1
        consequence = _field(node, "consequence")
        if consequence is not None:
            deepest = max(deepest, _nesting(consequence, depth + 1))
        alternative = _field(node, "alternative")
        if alternative is not None:
            # `else if` is a sibling branch of the same if, not a deeper one.
            deepest = max(deepest, _statement_nesting(alternative, depth) if alternative.type == "if_statement"
                          else _nesting(alternative, depth + 1))
        return deepest
    if node.type in _NESTING:
        return max(depth + 1, _nesting(node, depth + 1))
    return _nesting(node, depth)


def _qualified_call(function: Any, source: bytes, imports: dict[str, str]) -> tuple[str, str] | None:
    """``pkg.Func`` where ``pkg`` is an import alias -> (import path, Func)."""
    if function is None or function.type != "selector_expression":
        return None
    operand = _field(function, "operand")
    if operand is None or operand.type != "identifier" or _text(operand, source) not in imports:
        return None
    return imports[_text(operand, source)], _text(_field(function, "field"), source)


@dataclass
class _Scope:
    """Variables a function body can type: its receiver, parameters and ``var x T`` declarations."""

    receiver: str | None
    receiver_type: str | None
    variables: dict[str, str]
    info: FileInfo
    namespace: str

    def type_of(self, node: Any, source: bytes) -> str | None:
        if node is None:
            return None
        if node.type == "identifier":
            name = _text(node, source)
            if name == self.receiver:
                return self.receiver_type
            return self.variables.get(name)
        if node.type == "selector_expression":
            owner = self.type_of(_field(node, "operand"), source)
            if owner is not None:
                return self.info.fields.get(owner, {}).get(_text(_field(node, "field"), source))
        if node.type in ("parenthesized_expression", "unary_expression"):
            inner = _field(node, "operand") or (node.named_children[-1] if node.named_children else None)
            return self.type_of(inner, source)
        return None


def _scope(node: Any, source: bytes, info: FileInfo, namespace: str, owner: str | None) -> tuple[_Scope, int]:
    count, variables = _parameters(node, source, info.imports, namespace)
    for spec in (n for n in _walk(_field(node, "body") or node) if n.type == "var_spec"):
        resolved = type_name(_field(spec, "type"), source, info.imports, namespace)
        for name in (c for c in spec.named_children if c.type == "identifier"):
            if resolved:
                variables[_text(name, source)] = resolved
    receiver = _receiver(node, source) if node.type == "method_declaration" else None
    return _Scope(receiver, owner if receiver else None, variables, info, namespace), count


def callable_metrics(node: Any, source: bytes, info: FileInfo, namespace: str, owner: str | None) -> dict[str, Any]:
    scope, params = _scope(node, source, info, namespace, owner)
    body = _field(node, "body") or node
    cyclomatic, type_checks = 1, 0
    reads, writes, instantiates = set(), set(), set()
    for item in _walk(body):
        if item.type in _BRANCHES:
            cyclomatic += 1
        elif item.type == "binary_expression" and _text(_field(item, "operator"), source) in ("&&", "||"):
            cyclomatic += 1
        if item.type in ("type_switch_statement", "type_assertion_expression"):
            type_checks += 1
        if item.type == "selector_expression" and scope.receiver:
            operand = _field(item, "operand")
            if operand is not None and operand.type == "identifier" and _text(operand, source) == scope.receiver:
                name = _text(_field(item, "field"), source)
                parent = item.parent
                if parent is not None and parent.type == "call_expression" and _field(parent, "function") == item:
                    pass
                elif _is_write(item):
                    writes.add(name)
                else:
                    reads.add(name)
        if item.type == "composite_literal":
            resolved = type_name(_field(item, "type"), source, info.imports, namespace)
            if resolved:
                instantiates.add(resolved)
        if item.type == "call_expression":
            qualified = _qualified_call(_field(item, "function"), source, info.imports)
            if qualified and qualified[1].startswith(_CONSTRUCTOR_PREFIXES):
                instantiates.add(f"{qualified[0]}.{qualified[1]}")
    return {"metric_schema": METRIC_SCHEMA, "cyclomatic": cyclomatic, "max_nesting": _nesting(body),
            "param_count": params, "reads_properties": sorted(reads), "writes_properties": sorted(writes),
            "type_checks": type_checks, "instantiates": sorted(instantiates),
            "loc": node.end_point.row - node.start_point.row + 1}


def _is_write(selector: Any) -> bool:
    parent = selector.parent
    if parent is not None and parent.type in ("inc_statement", "dec_statement"):
        return True
    if parent is not None and parent.type == "expression_list":
        holder = parent.parent
        if holder is not None and holder.type == "assignment_statement" and _field(holder, "left") == parent:
            return True
    return False


def class_metrics(spec: Any, info: FileInfo, fqn: str) -> dict[str, Any]:
    fields = info.fields.get(fqn, {})
    return {"metric_schema": METRIC_SCHEMA,
            "constructor_dependencies": [{"name": name, "type": kind} for name, kind in fields.items()],
            "loc": spec.end_point.row - spec.start_point.row + 1}


def content_hash(code: str) -> str:
    return hashlib.sha256(code.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def sites(node: Any, source: bytes, info: FileInfo, namespace: str, owner: str | None, scope_name: str,
          relative: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(calls, inputs) of one function or method, in the shape ``PhpFacts.sites`` reads."""
    scope, _count = _scope(node, source, info, namespace, owner)
    calls, inputs = [], []
    body = _field(node, "body") or node
    for item in _walk(body):
        line = item.start_point.row + 1
        if item.type == "call_expression":
            function = _field(item, "function")
            qualified = _qualified_call(function, source, info.imports)
            if qualified:
                calls.append({"kind": "function", "name": qualified[1], "class": None, "receiver": None,
                              "receiver_type": None, "symbol": f"{qualified[0]}.{qualified[1]}", "line": line,
                              "scope": scope_name})
            elif function is not None and function.type == "selector_expression":
                operand = _field(function, "operand")
                receiver = (f"var:{_text(operand, source)}" if operand is not None and operand.type == "identifier"
                            else "expr")
                calls.append({"kind": "method", "name": _text(_field(function, "field"), source), "class": None,
                              "receiver": receiver, "receiver_type": scope.type_of(operand, source),
                              "symbol": None, "line": line, "scope": scope_name})
            elif function is not None and function.type == "identifier":
                calls.append({"kind": "function", "name": _text(function, source), "class": None, "receiver": None,
                              "receiver_type": None, "symbol": None, "line": line, "scope": scope_name})
        elif item.type == "selector_expression":
            parent = item.parent
            if parent is not None and parent.type == "call_expression" and _field(parent, "function") == item:
                continue
            owner_type = scope.type_of(_field(item, "operand"), source)
            if owner_type and "." in owner_type:   # a field of a package type, such as net/http.Request.Body
                inputs.append({"kind": "field_read", "name": f"{owner_type}.{_text(_field(item, 'field'), source)}",
                               "line": line, "scope": scope_name})
    return calls, inputs


class GoFacts:
    """Read-only view over a ``go-facts-1`` export, as tracer sites."""

    language = "go"

    def __init__(self, payload: dict[str, Any]) -> None:
        if payload.get("schema") != FACTS_SCHEMA:
            raise ValueError(f"unsupported facts schema {payload.get('schema')!r}")
        self.payload = payload

    def sites(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for file in self.payload.get("files") or []:
            for call in file.get("calls") or []:
                out.append({"language": "go", "file": file["path"], "line": call.get("line"), "scope": call.get("scope"),
                            "call": {key: call.get(key) for key in ("kind", "name", "class", "receiver", "receiver_type",
                                                                    "symbol")}})
            for item in file.get("inputs") or []:
                out.append({"language": "go", "file": file["path"], "line": item.get("line"), "scope": item.get("scope"),
                            "input": {"kind": item.get("kind"), "name": item.get("name")}})
        return out


def facts_for_workspace(root: Any, archive_sha256: str | None = None, within: frozenset[str] | None = None) -> GoFacts | None:
    """Go call facts for an extracted revision: stored ones when present, else produced (and stored)."""
    from agent.core.facts import has_language_files, load_facts, store_facts
    from projects import ts_index

    stored = load_facts(archive_sha256, "go", within) if archive_sha256 else None
    if stored is not None and stored.get("schema") != FACTS_SCHEMA:
        stored = None
    if stored is None:
        if not has_language_files(root, (".go",)):
            return None
        stored = ts_index.produce_chunks(root, "go").get("facts")
        if not stored:
            return None
        if archive_sha256:
            store_facts(archive_sha256, "go", stored)
    try:
        return GoFacts(stored)
    except ValueError:
        return None
