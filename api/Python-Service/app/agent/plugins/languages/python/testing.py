"""Python ``test_conventions``: pytest and unittest tests, read from Python facts. Tests are never run.

One ``TestRecord`` per test class (``Test*`` classes and ``unittest.TestCase`` subclasses) and one per
module for module-level ``test_*`` functions. References are what the Code Quality testing check and the
regression check match against: route-like paths passed to test-client calls, ``reverse('name')`` URL
names, and the project modules and symbols the test file imports.
"""

from __future__ import annotations

import ast
import re
from agent.core.python_facts import PythonFacts, PythonModule, argument, dotted
from agent.core.records import TestRecord
from agent.core.revision import RevisionContext

_ROUTE = re.compile(r"^/[A-Za-z0-9_{}<>\-./:]*$")
_CLIENT_CALLS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "open", "generic", "fetch"}
MAX_REFERENCES = 300


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.startswith("test_") or name.endswith("_test.py") or name == "tests.py"


def _route_like(value: str | None) -> bool:
    return bool(value) and len(value) <= 200 and bool(_ROUTE.match(value)) and len(value) > 1  # type: ignore[arg-type]


def _references(facts: PythonFacts, module: PythonModule, node: ast.AST) -> list[str]:
    found: list[str] = []
    for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
        name = dotted(call.func) or ""
        last = name.rsplit(".", 1)[-1]
        if last in _CLIENT_CALLS:
            # client.get('/x'), client.request('GET', '/x'), client.generic('GET', '/x')
            for position in (0, 1):
                value = (facts.string(argument(call, position), module) or "").split("?", 1)[0]
                if _route_like(value):
                    found.append(value)
                    break
        elif last in ("reverse", "url_for", "url_path_for"):
            value = facts.string(argument(call, 0), module)
            if value:
                found.append(f"name:{value}")
    return found


def _project_imports(facts: PythonFacts, module: PythonModule) -> list[str]:
    targets = []
    for target in module.imports.values():
        if facts.module(target) is not None or facts.definition(target) is not None:
            targets.append(target)
    return sorted(set(targets))


def _is_test_case(cls: ast.ClassDef, module: PythonModule) -> str | None:
    """``unittest`` when the class extends a TestCase, ``pytest`` for a plain ``Test*`` class, else None."""
    for base in cls.bases:
        name = dotted(base) or ""
        if (module.resolve(name) or name).endswith("TestCase"):
            return "unittest"
    if cls.name.startswith("Test") and not any(
            isinstance(n, ast.FunctionDef) and n.name == "__init__" for n in cls.body):
        return "pytest"
    return None


def provide_tests(context: RevisionContext, facts: PythonFacts) -> list[TestRecord]:
    records: list[TestRecord] = []
    for module in facts.files():
        if not is_test_file(module.path):
            continue
        imports = _project_imports(facts, module)
        functions = [n for n in module.tree.body
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")]
        if functions:
            kept = tuple(dict.fromkeys([*(ref for fn in functions for ref in _references(facts, module, fn)), *imports]))
            records.append(TestRecord(framework="pytest", file=module.path, test_class=module.name,
                                      methods=tuple(fn.name for fn in functions),
                                      references=kept[:MAX_REFERENCES], references_cut=len(kept) > MAX_REFERENCES))
        for cls in (n for n in module.tree.body if isinstance(n, ast.ClassDef)):
            runner = _is_test_case(cls, module)
            if runner is None:
                continue
            methods = tuple(n.name for n in cls.body
                            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test"))
            kept = tuple(dict.fromkeys([*_references(facts, module, cls), *imports]))
            records.append(TestRecord(framework=runner, file=module.path, test_class=f"{module.name}.{cls.name}",
                                      methods=methods,
                                      references=kept[:MAX_REFERENCES], references_cut=len(kept) > MAX_REFERENCES))
    return records
