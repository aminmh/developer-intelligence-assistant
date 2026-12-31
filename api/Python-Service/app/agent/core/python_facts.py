"""Python language facts for framework plugins: modules parsed with Python's own ``ast``.

Decision: @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md and
@.archcore/test-bootstrapper/python-facts-come-from-the-standard-ast-parser.adr.md. ``ast.parse`` reads source
without importing or running it, so no project code executes. Files that do not parse on the service's
Python (Python 2 syntax, very new syntax) are listed in ``errors``; plugins report them as gaps.

Unlike PHP facts these are cheap to build, so they are kept in memory per ``RevisionContext`` and not stored.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

MAX_FILES = 4000
MAX_FILE_BYTES = 1_000_000
SKIP_PARTS = {".venv", "venv", "env", ".env", "site-packages", "__pycache__", ".tox", ".nox", "node_modules",
              "build", "dist", ".eggs", ".mypy_cache", ".pytest_cache"}


def module_name(path: str) -> str:
    """``app/routers/users.py`` → ``app.routers.users``; ``app/__init__.py`` → ``app``."""
    stem = re.sub(r"\.py$", "", path)
    parts = [part for part in stem.split("/") if part]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def symbol_path(path: str) -> str:
    """The namespace the language indexer gives a Python file (``projects/lang_index._module_dotted``)."""
    stem = re.sub(r"\.py$", "", path, flags=re.IGNORECASE)
    parts = []
    for part in stem.split("/"):
        name = re.sub(r"\W", "_", part, flags=re.ASCII)
        if not name or name[0].isdigit():
            name = f"_{name}"
        parts.append(name)
    return "\\".join(parts)


def dotted(node: ast.AST | None) -> str | None:
    """``a.b.c`` for a Name/Attribute chain, else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def call_name(node: ast.AST | None) -> str | None:
    return dotted(node.func) if isinstance(node, ast.Call) else None


def keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def argument(call: ast.Call, position: int, name: str | None = None) -> ast.AST | None:
    if name is not None and (value := keyword(call, name)) is not None:
        return value
    positional = [arg for arg in call.args if not isinstance(arg, ast.Starred)]
    return positional[position] if position < len(positional) else None


@dataclass
class PythonModule:
    path: str                                   # relative to the revision root
    name: str                                   # dotted module name
    tree: ast.Module
    imports: dict[str, str] = field(default_factory=dict)    # local name → dotted target
    constants: dict[str, ast.AST] = field(default_factory=dict)  # module-level NAME = <expr>

    @property
    def package(self) -> str:
        return self.name if self.path.endswith("__init__.py") else self.name.rpartition(".")[0]

    def resolve(self, name: str | None) -> str | None:
        """A local dotted name with its first part replaced by what it was imported as."""
        if not name:
            return None
        head, _, rest = name.partition(".")
        target = self.imports.get(head)
        if target is None:
            return None
        return f"{target}.{rest}" if rest else target


@dataclass
class PythonFacts:
    modules: dict[str, PythonModule]            # path → module
    errors: list[tuple[str, str]] = field(default_factory=list)   # (path, reason) for files that did not parse
    truncated: bool = False

    def __post_init__(self) -> None:
        self._by_name = {module.name: module for module in self.modules.values()}

    def files(self) -> Iterator[PythonModule]:
        return iter(self.modules.values())

    def module(self, dotted_name: str | None) -> PythonModule | None:
        """The module of that dotted name; archives often wrap or nest the import root, so a unique
        suffix match (``app.urls`` for ``src.app.urls``) also counts."""
        if not dotted_name:
            return None
        found = self._by_name.get(dotted_name)
        if found is not None:
            return found
        matches = [m for name, m in self._by_name.items() if name.endswith("." + dotted_name)]
        return matches[0] if len(matches) == 1 else None

    def definition(self, target: str | None, depth: int = 0) -> tuple[PythonModule, ast.AST] | None:
        """The module-level function, class or assignment a dotted target names (``app.views.detail``)."""
        if not target or depth > 6:
            return None
        module_part, _, name = target.rpartition(".")
        module = self.module(module_part)
        if module is None or not name:
            return None
        for node in module.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
                return module, node
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return module, node
        # Re-exported from a package's __init__: follow its import once.
        forwarded = module.imports.get(name)
        if forwarded and forwarded != target:
            return self.definition(forwarded, depth + 1)
        return None

    def string(self, node: ast.AST | None, module: PythonModule | None = None, depth: int = 0) -> str | None:
        """A string value: literals, ``+`` and implicit concatenation, f-strings without fields, and
        module-level string constants (also imported ones)."""
        if node is None or depth > 6:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr) and all(isinstance(v, ast.Constant) for v in node.values):
            return "".join(str(v.value) for v in node.values)  # type: ignore[attr-defined]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.string(node.left, module, depth + 1), self.string(node.right, module, depth + 1)
            return left + right if left is not None and right is not None else None
        if isinstance(node, ast.Name) and module is not None:
            if node.id in module.constants:
                return self.string(module.constants[node.id], module, depth + 1)
            found = self.definition(module.imports.get(node.id))
            if found and isinstance(found[1], ast.Assign):
                return self.string(found[1].value, found[0], depth + 1)
        return None

    def strings(self, node: ast.AST | None, module: PythonModule | None = None) -> list[str]:
        """String items of a list, tuple or set literal; a single string as one item."""
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [s for s in (self.string(item, module) for item in node.elts) if s is not None]
        single = self.string(node, module)
        return [single] if single is not None else []


def import_base(node: ast.ImportFrom, package: str) -> str:
    """The dotted module a ``from … import`` reads, with a relative one made absolute."""
    base = node.module or ""
    if node.level:
        parts = package.split(".") if package else []
        parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
        base = ".".join([*parts, *([base] if base else [])])
    return base


def _imports(tree: ast.Module, module: str, is_package: bool) -> dict[str, str]:
    package = module if is_package else module.rpartition(".")[0]
    mapping: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    mapping[alias.asname] = alias.name
                else:
                    head = alias.name.split(".", 1)[0]
                    mapping.setdefault(head, head)
        elif isinstance(node, ast.ImportFrom):
            base = import_base(node, package)
            for alias in node.names:
                if alias.name != "*":
                    mapping[alias.asname or alias.name] = f"{base}.{alias.name}" if base else alias.name
    return mapping


def _constants(tree: ast.Module) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            found[node.target.id] = node.value
    return found


def parse_module(path: str, text: str) -> PythonModule | None:
    """One file parsed on its own (``setup.py`` during detection); None when it does not parse."""
    try:
        tree = ast.parse(text, filename=path)
    except (SyntaxError, ValueError):
        return None
    name = module_name(path)
    return PythonModule(path=path, name=name, tree=tree, imports=_imports(tree, name, path.endswith("__init__.py")),
                        constants=_constants(tree))


def top_level_imports(tree: ast.Module) -> set[str]:
    """First parts of the absolute imports anywhere in a module (``import flask.views`` → ``flask``).

    Relative imports are the project's own. Text in comments and strings is not an import.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            found.add(node.module.split(".", 1)[0])
    return found


def python_paths(files: tuple[str, ...] | list[str]) -> list[str]:
    return [path for path in files if path.endswith(".py") and not SKIP_PARTS & set(path.split("/")[:-1])]


def build_facts(context: Any) -> PythonFacts | None:
    """Facts for every Python file of a ``RevisionContext``; None when it has no Python files."""
    paths = python_paths(context.files)
    if not paths:
        return None
    modules: dict[str, PythonModule] = {}
    errors: list[tuple[str, str]] = []
    for path in paths[:MAX_FILES]:
        text = context.read_text(path, MAX_FILE_BYTES)
        if text is None:
            errors.append((path, "unreadable or larger than 1 MB"))
            continue
        try:
            tree = ast.parse(text, filename=path)
        except (SyntaxError, ValueError) as exc:
            errors.append((path, f"does not parse on this Python ({type(exc).__name__} at line {getattr(exc, 'lineno', '?')})"))
            continue
        name = module_name(path)
        modules[path] = PythonModule(path=path, name=name, tree=tree,
                                     imports=_imports(tree, name, path.endswith("__init__.py")),
                                     constants=_constants(tree))
    return PythonFacts(modules=modules, errors=errors, truncated=len(paths) > MAX_FILES)


__all__ = ["PythonFacts", "PythonModule", "argument", "build_facts", "call_name", "dotted", "import_base", "keyword", "module_name",
           "parse_module", "python_paths", "symbol_path", "top_level_imports"]
