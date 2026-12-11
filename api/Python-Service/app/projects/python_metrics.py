"""``code-metrics-1`` for Python with the standard library's ``ast`` (metric profile ``python-1``).

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 25-27. Python's own parser reads
one file at a time, so this is a syntax-tier producer: names are resolved through the module's
imports only, and ``resolved_types`` (cross-file type resolution) is not supplied, which leaves
the concrete-dependency and unsupported-override rules unavailable for Python.

Profile ``python-1``:

- units: classes; methods are the functions directly in a class body.
- ``cyclomatic``: 1 + ``if``/``elif``, ``for``/``async for``, ``while``, ``except``, conditional
  expressions, comprehension ``if`` clauses, ``match`` cases with a guard, and each extra operand
  of ``and``/``or``.
- ``max_nesting``: ``if``, ``for``, ``while``, ``with``, ``try`` and ``match`` blocks.
- ``type_checks``: calls to ``isinstance`` and ``issubclass``.
- ``reads_properties`` / ``writes_properties``: ``self.<name>`` loads and stores.
- ``instantiates``: calls whose callee is a capitalized name, resolved through the imports to a
  dotted name (``requests.Session``).
- ``throws``: ``raise X`` / ``raise X(...)`` targets, resolved the same way.
- ``param_count``: parameters without ``self`` and ``cls``.
- ``constructor_dependencies``: annotated ``__init__`` parameters.
Nested functions, lambdas and nested classes are not counted in their enclosing method.
"""
from __future__ import annotations

import ast
import builtins
import hashlib
from typing import Any

METRIC_SCHEMA = "code-metrics-1"
METRIC_PROFILE = "python-1"
METRIC_FIELDS = ("cyclomatic", "max_nesting", "param_count", "reads_properties", "writes_properties",
                 "type_checks", "instantiates", "throws", "constructor_dependencies", "loc")
_NESTING = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.Match)
_TRY_STAR = getattr(ast, "TryStar", None)
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def resolve(name: str | None, imports: dict[str, str], module: str) -> str | None:
    """A dotted name resolved through the module's imports; local names get the module prefix."""
    if not name:
        return None
    if "." not in name and hasattr(builtins, name):
        return name                                  # int, ValueError, NotImplementedError
    head, _, rest = name.partition(".")
    if head in imports:
        return imports[head] + (f".{rest}" if rest else "")
    return name if "." in name else f"{module}.{name}"


def _body_nodes(node: ast.AST):
    """Every node in a function body, without entering nested functions, lambdas or classes."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        current = stack.pop()
        yield current
        if not isinstance(current, _SCOPES):
            stack.extend(ast.iter_child_nodes(current))


def _nesting(node: ast.AST, depth: int = 0) -> int:
    deepest = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _SCOPES):
            continue
        nested = isinstance(child, _NESTING) or (_TRY_STAR is not None and isinstance(child, _TRY_STAR))
        deepest = max(deepest, _nesting(child, depth + 1 if nested else depth))
    return deepest


def _cyclomatic(node: ast.AST) -> int:
    count = 1
    for item in _body_nodes(node):
        if isinstance(item, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler)):
            count += 1
        elif isinstance(item, ast.comprehension):
            count += len(item.ifs)
        elif isinstance(item, ast.BoolOp):
            count += len(item.values) - 1
        elif isinstance(item, ast.match_case) and item.guard is not None:
            count += 1
    return count


def method_metrics(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: dict[str, str], module: str,
                   start: int, end: int | None) -> dict[str, Any]:
    reads: set[str] = set()
    writes: set[str] = set()
    instantiates: set[str] = set()
    throws: set[str] = set()
    type_checks = 0
    raised = {id(item.exc) for item in _body_nodes(node) if isinstance(item, ast.Raise) and item.exc is not None}
    for item in _body_nodes(node):
        if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id == "self":
            (writes if isinstance(item.ctx, (ast.Store, ast.Del)) else reads).add(item.attr)
        elif isinstance(item, ast.Call):
            callee = _dotted(item.func)
            if callee in ("isinstance", "issubclass"):
                type_checks += 1
            elif (callee and id(item) not in raised and callee.rsplit(".", 1)[-1][:1].isupper()
                  and not callee.startswith("self.")):
                resolved = resolve(callee, imports, module)
                if resolved:
                    instantiates.add(resolved)
        elif isinstance(item, ast.Raise) and item.exc is not None:
            target = item.exc.func if isinstance(item.exc, ast.Call) else item.exc
            resolved = resolve(_dotted(target), imports, module)
            if resolved:
                throws.add(resolved)
    params = [arg.arg for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]]
    params += [arg.arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None]
    return {
        "metric_schema": METRIC_SCHEMA,
        "cyclomatic": _cyclomatic(node),
        "max_nesting": _nesting(node),
        "param_count": len([name for name in params if name not in ("self", "cls")]),
        "reads_properties": sorted(reads),
        "writes_properties": sorted(writes),
        "type_checks": type_checks,
        "instantiates": sorted(instantiates),
        "throws": sorted(throws),
        "loc": max(1, (end or start) - start + 1),
    }


def class_metrics(node: ast.ClassDef, imports: dict[str, str], module: str, start: int,
                  end: int | None) -> dict[str, Any]:
    dependencies: list[dict[str, str]] = []
    for child in node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == "__init__":
            for arg in [*child.args.posonlyargs, *child.args.args, *child.args.kwonlyargs]:
                if arg.arg in ("self", "cls") or arg.annotation is None:
                    continue
                annotation = arg.annotation
                if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
                    name = annotation.value          # a string annotation: "Repository"
                else:
                    name = _dotted(annotation)
                resolved = resolve(name, imports, module) if name else None
                if resolved:
                    dependencies.append({"name": arg.arg, "type": resolved})
    return {"metric_schema": METRIC_SCHEMA, "constructor_dependencies": dependencies,
            "loc": max(1, (end or start) - start + 1)}


def content_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()
