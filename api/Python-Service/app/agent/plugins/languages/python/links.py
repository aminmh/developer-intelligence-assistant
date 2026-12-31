"""Python ``source_links``: what each file loads and what its top-level names use, read with ``ast``.

Spec: @.archcore/test-bootstrapper/test-readiness.spec.md. Nothing is imported or run. ``loads`` holds every
import, also inside functions, every string that names a project module or file, and the ``conftest.py`` files
pytest reads for a test. ``uses`` follows a name to the file that defines it, through re-exports.
"""

from __future__ import annotations

import ast
import sys
from typing import Any, Iterator

from agent.core.python_facts import PythonFacts, PythonModule, dotted, import_base, module_name, python_paths
from agent.core.records import SourceLinkRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.python.testing import is_test_file

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_BLOCKS = (ast.If, ast.Try, ast.With, ast.For, ast.While)
MAX_HOPS = 6


class _Modules:
    """Project files by dotted module name, also below an import root such as ``src/``."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = set(paths)
        self.exact = {module_name(path): path for path in paths}
        self.suffixes: dict[str, list[str]] = {}
        for name, path in self.exact.items():
            parts = name.split(".")
            for start in range(1, len(parts)):
                self.suffixes.setdefault(".".join(parts[start:]), []).append(path)

    def named(self, name: str) -> list[str]:
        """Every file the module name can stand for; the standard library's own names stay its own."""
        if name in self.exact:
            return [self.exact[name]]
        return [] if name in sys.stdlib_module_names else self.suffixes.get(name, [])

    def split(self, target: str) -> tuple[str, list[str]] | None:
        """``app.prices.Cart.total`` → its one file and ``["Cart", "total"]``."""
        parts = target.split(".")
        for taken in range(len(parts), 0, -1):
            found = self.named(".".join(parts[:taken]))
            if found:
                return (found[0], parts[taken:]) if len(found) == 1 else None
        return None

    def loaded(self, target: str) -> set[str]:
        """The files importing a dotted target may read: the module and the packages above it."""
        parts, found = target.split("."), set()
        for taken in range(len(parts), 0, -1):
            found.update(self.named(".".join(parts[:taken])))
        return found


def _statements(body: list[ast.stmt]) -> Iterator[tuple[tuple[str, ...], ast.stmt]]:
    """(names it defines, statement) for a module's statements, also those inside ``if`` and ``try``."""
    for node in body:
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            yield (node.name,), node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            yield tuple(name.id for target in targets for name in ast.walk(target)
                        if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store)), node
        elif isinstance(node, _BLOCKS):
            for part in ("body", "orelse", "finalbody"):
                yield from _statements(getattr(node, part, []) or [])
            for handler in getattr(node, "handlers", []):
                yield from _statements(handler.body)
            for value in (getattr(node, "test", None), getattr(node, "iter", None), *getattr(node, "items", [])):
                if value is not None:
                    yield (), value
        else:
            yield (), node


def _parts(body: list[ast.stmt]) -> Iterator[tuple[tuple[str, ...], list[ast.AST]]]:
    """(parts, code) of a module: a class gives itself and each of its methods."""
    for names, node in _statements(body):
        if isinstance(node, ast.ClassDef):
            methods = [item for item in node.body if isinstance(item, _FUNCTIONS)]
            for method in methods:
                yield (f"{node.name}.{method.name}",), [method]
            yield names, [*node.bases, *node.keywords, *node.decorator_list, *(item for item in node.body if item not in methods)]
        else:
            yield names or ("",), [node]


def _called(tree: ast.Module) -> tuple[tuple[int, int], ...]:
    """Lines of function bodies. Importing a file runs its other lines, so only these show that a test ran the code."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, _FUNCTIONS):
            body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
            if body and body[0].lineno > node.lineno:
                found.append((body[0].lineno, node.end_lineno or body[0].lineno))
    return tuple(found)


def _code(node: ast.AST) -> Iterator[ast.AST]:
    """The nodes that run. An annotation only names a type, so of it only calls count (``Depends(get_cart)``)."""
    stack: list[tuple[ast.AST, bool]] = [(node, False)]
    while stack:
        current, annotation = stack.pop()
        if not annotation or isinstance(current, ast.Call):
            annotation = False
            yield current
        for name, value in ast.iter_fields(current):
            inside = annotation or name in ("annotation", "returns")
            for child in value if isinstance(value, list) else (value,):
                if isinstance(child, ast.AST):
                    stack.append((child, inside))


class _Links:
    def __init__(self, facts: PythonFacts, paths: list[str]) -> None:
        self.facts, self.modules = facts, _Modules(paths)
        self.names: dict[str, set[str]] = {}
        self.stars: dict[str, list[str]] = {}
        for module in facts.files():
            self.names[module.path] = {name for names, _ in _statements(module.tree.body) for name in names}
            self.stars[module.path] = [import_base(node, module.package) for node in module.tree.body
                                       if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names)]

    def find(self, target: str, hops: int = 0) -> tuple[str, str] | None:
        """(file, top-level name) a dotted target names, through ``from x import name`` in a package's __init__."""
        found = self.modules.split(target) if hops < MAX_HOPS else None
        if found is None or not found[1]:
            return None
        return self.defined(found[0], found[1][0], hops)

    def defined(self, path: str, name: str, hops: int = 0) -> tuple[str, str] | None:
        if name in self.names.get(path, ()):
            return path, name
        module = self.facts.modules.get(path)
        if module is None or hops >= MAX_HOPS:
            return None
        if name in module.imports:
            return self.find(module.imports[name], hops + 1)
        return next((found for star in self.stars[path] if (found := self.find(f"{star}.{name}", hops + 1))), None)

    def fixture(self, path: str, name: str) -> tuple[str, str] | None:
        """The function a pytest parameter stands for: in the file, or in a ``conftest.py`` above it."""
        if name in self.names.get(path, ()):
            return path, name
        return next((found for conftest in self.conftests(path) if (found := self.defined(conftest, name))), None)

    def conftests(self, path: str) -> list[str]:
        """The nearest first, as pytest looks fixtures up."""
        folders = path.split("/")[:-1]
        candidates = ["/".join([*folders[:depth], "conftest.py"]) for depth in range(len(folders), -1, -1)]
        return [candidate for candidate in candidates if candidate in self.modules.paths and candidate != path]

    def record(self, module: PythonModule) -> SourceLinkRecord:
        path = module.path
        pytest_file = is_test_file(path) or path.rsplit("/", 1)[-1] == "conftest.py"
        loads: set[str] = set(self.conftests(path)) if pytest_file else set()
        uses: set[tuple[str, str, str]] = set()
        members: set[tuple[str, str]] = set()
        replaces: set[tuple[str, str]] = set()
        unfollowed = None
        for owners, code in _parts(module.tree.body):
            chains: set[str] = set()
            parameters: set[str] = set()
            for node in (inner for item in code for inner in _code(item)):
                if isinstance(node, ast.Attribute):
                    members.update((owner, node.attr) for owner in owners)
                    if chain := dotted(node):
                        chains.add(chain)
                elif isinstance(node, ast.Name):
                    chains.add(node.id)
                elif isinstance(node, ast.arg):
                    parameters.add(node.arg)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        loads |= self.modules.loaded(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    base = import_base(node, module.package)
                    for alias in node.names:
                        loads |= self.modules.loaded(base if alias.name == "*" else f"{base}.{alias.name}".lstrip("."))
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    loads |= self._named_in(node.value)
                elif isinstance(node, ast.Call):
                    if self._computed_import(node):
                        unfollowed = f"{path} imports a module by a computed name (line {node.lineno})."
                    replaces |= self._replaced(node, module)
            targets: set[tuple[str, str]] = set()
            for chain in chains:
                head = chain.split(".", 1)[0]
                if head in parameters:
                    continue
                found = self.find(module.resolve(chain) or "") if head in module.imports else self.defined(path, head)
                if found:
                    targets.add(found)
            if pytest_file:
                targets.update(found for name in parameters if (found := self.fixture(path, name)))
            uses.update((owner, *target) for owner in owners for target in targets if target != (path, owner))
        methods = tuple((node.name, item.name) for _names, node in _statements(module.tree.body) if isinstance(node, ast.ClassDef)
                        for item in node.body if isinstance(item, _FUNCTIONS))
        return SourceLinkRecord("python", path, tuple(sorted(self.names[path])), loads=tuple(sorted(loads - {path})),
                                uses=tuple(sorted(uses)), members=tuple(sorted(members)), methods=methods,
                                replaces=tuple(sorted(replaces)), called=_called(module.tree), unfollowed=unfollowed)

    @staticmethod
    def _computed_import(call: ast.Call) -> bool:
        name = (dotted(call.func) or "").rsplit(".", 1)[-1]
        return name in ("import_module", "__import__") and bool(call.args) and not isinstance(call.args[0], ast.Constant)

    def _replaced(self, call: ast.Call, module: PythonModule) -> set[tuple[str, str]]:
        """What ``patch("app.prices.total")``, ``patch.object(prices, "total")`` or ``setattr(...)`` puts a stand-in for."""
        name = dotted(call.func) or ""
        if not call.args or name.rsplit(".", 1)[-1] not in ("patch", "setattr") and not name.endswith("patch.object"):
            return set()
        first, second = call.args[0], call.args[1] if len(call.args) > 1 else None
        target = first.value if isinstance(first, ast.Constant) else module.resolve(dotted(first))
        if isinstance(second, ast.Constant) and not isinstance(first, ast.Constant) and target:
            target = f"{target}.{second.value}"
        found = self.find(target) if isinstance(target, str) else None
        return {found} if found else set()

    def _named_in(self, value: str) -> set[str]:
        """Files a string names: ``"app.tasks.send"`` for a patch, a task or a setting, ``"app/cli.py"`` for a script."""
        if not 2 < len(value) <= 200 or " " in value or "\n" in value:
            return set()
        if value in self.modules.paths:
            return {value}
        return self.modules.loaded(value) if "." in value and value.replace(".", "_").isidentifier() else set()


def provide_links(context: RevisionContext, facts: PythonFacts) -> list[Any]:
    links = _Links(facts, python_paths(context.files))
    broken = [SourceLinkRecord("python", path, (), unfollowed=f"{path} {reason}, so what it imports is not known.")
              for path, reason in facts.errors]
    return [*(links.record(module) for module in facts.files()), *broken]
