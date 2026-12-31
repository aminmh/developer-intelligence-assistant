"""Which definition of the project each Python call reaches.

Spec: @.archcore/graph-gaps/python-calls-between-files.spec.md. Imports, base classes, annotations and constructors are
followed by rule. A name these rules do not resolve is not linked: a definition is never chosen by its name alone.
Nothing of the project is imported or run. Every file is read twice, so that one syntax tree at a time is in memory;
between the two, only names, bases, annotations and imports are kept.
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Callable, Iterable, Iterator

MAX_HOPS = 5              # an imported name followed through packages that import it themselves
MAX_BASES = 30            # classes in one inheritance order
MAX_DEPTH = 20            # one expression, such as a chain of calls
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.Lambda)
# The nodes that give a name a meaning.
_BINDING = (ast.Name, ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, *_SCOPES, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.Global)
_SOURCE_FOLDERS = ("", "src", "lib")

# What a name or expression stands for.
#   ("module", file) · ("package", dotted name, …): `import a.b` binds `a` · ("def", file, name): a function or class ·
#   ("variable", file, name): one of a module
Entity = tuple[str, ...]


@dataclass(frozen=True)
class Link:
    """One call: ``kind`` is a reference kind of the symbol graph; ``owner`` is the class of a method."""

    kind: str
    file: str
    name: str
    owner: str | None
    line: int


@dataclass
class _Fact:
    """What one assignment says about the type of an attribute or variable."""

    annotation: ast.expr | None
    value: ast.expr | None = None
    imports: dict[str, Any] = field(default_factory=dict)                       # of the function that assigns it
    parameters: dict[str, ast.expr | None] = field(default_factory=dict)        # and its parameters' annotations


@dataclass
class _Method:
    returns: ast.expr | None = None
    is_property: bool = False


@dataclass
class _Class:
    bases: list[ast.expr]
    methods: dict[str, _Method] = field(default_factory=dict)
    fields: dict[str, list["_Fact"]] = field(default_factory=dict)


@dataclass
class _File:
    imports: dict[str, Any] = field(default_factory=dict)
    stars: list[tuple[str, int]] = field(default_factory=list)
    functions: dict[str, ast.expr | None] = field(default_factory=dict)      # name -> return annotation
    classes: dict[str, _Class] = field(default_factory=dict)
    variables: dict[str, list[_Fact]] = field(default_factory=dict)


@dataclass
class _Scope:
    file: str
    cls: str | None = None
    imports: dict[str, Any] = field(default_factory=dict)
    hidden: set[str] = field(default_factory=set)        # local names that are no import: they hide the module's
    types: dict[str, tuple[str, str]] = field(default_factory=dict)
    self_name: str | None = None                           # `self` or `cls` of the method


def _walk(nodes: Iterable[ast.AST], skip: tuple[type, ...] = ()) -> Iterator[ast.AST]:
    stack = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, skip):
            continue
        yield node
        for name in node._fields:                              # as ast.iter_child_nodes does, at half its cost
            value = getattr(node, name, None)
            if value.__class__ is list:
                stack.extend(item for item in value if isinstance(item, ast.AST))
            elif isinstance(value, ast.AST):
                stack.append(value)


def _arguments(node: Any) -> list[ast.arg]:
    args = node.args
    return [*args.posonlyargs, *args.args, *args.kwonlyargs, *(arg for arg in (args.vararg, args.kwarg) if arg)]


def _assignments(nodes: Iterable[ast.AST]) -> list[tuple[str, ast.expr | None, ast.expr | None]]:
    """(name, annotation, value) of each statement that assigns one variable, in the order of the source."""
    found = []
    for node in nodes:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            found.append((node.lineno, node.targets[0].id, None, node.value))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            found.append((node.lineno, node.target.id, node.annotation, node.value))
    return [tuple(item[1:]) for item in sorted(found, key=lambda item: item[0])]


def _bindings(nodes: Iterable[ast.AST]) -> tuple[dict[str, Any], list[tuple[str, int]]]:
    """The names that import statements bind, unresolved; and the modules of `from x import *`."""
    bound: dict[str, Any] = {}
    stars: list[tuple[str, int]] = []
    for node in sorted((node for node in nodes if isinstance(node, (ast.Import, ast.ImportFrom))), key=lambda node: node.lineno):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bound.setdefault(alias.asname, ("import", alias.name))
                else:
                    bound.setdefault(alias.name.split(".")[0], ("package", alias.name.split(".")[0], alias.name))
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    stars.append((node.module or "", node.level))
                else:
                    bound.setdefault(alias.asname or alias.name, ("from", node.module or "", node.level, alias.name))
    return bound, stars


class ProjectLinks:
    """``add`` every file, then ask for the calls of each function."""

    def __init__(self, files: Iterable[str]) -> None:
        self.paths = set(files)
        self.files: dict[str, _File] = {}
        self._packages = {str(PurePosixPath(path).parent) for path in self.paths if PurePosixPath(path).name == "__init__.py"}
        self._roots: set[str] | None = None              # package folders that are import roots, too
        self._modules: dict[tuple[str, str], str | None] = {}
        self._orders: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self._known: dict[tuple[str, ...], tuple[str, str] | None] = {}          # types of attributes and variables

    # ── first reading ────────────────────────────────────────────────────────

    def add(self, path: str, tree: ast.Module) -> None:
        # An import below `if` or `try` at the top of a module is one of the module's, too.
        entry = _File()
        entry.imports, entry.stars = _bindings(_walk(tree.body, (*_SCOPES, ast.ClassDef)))
        for node in _walk(tree.body, (*_SCOPES, ast.ClassDef)):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                entry.variables.setdefault(node.id, []).append(_Fact(None))             # until its assignment is read
        for name, annotation, value in _assignments(_walk(tree.body, (*_SCOPES, ast.ClassDef))):
            entry.variables[name].remove(_Fact(None))
            entry.variables[name].append(_Fact(annotation, value))
        for node in tree.body:
            if isinstance(node, _FUNCTIONS):
                entry.functions[node.name] = node.returns
            elif isinstance(node, ast.ClassDef):
                entry.classes[node.name] = self._class(node)
        self.files[path] = entry

    @staticmethod
    def _class(node: ast.ClassDef) -> _Class:
        found = _Class(bases=list(node.bases))
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                found.fields.setdefault(item.target.id, []).append(_Fact(item.annotation))
            if not isinstance(item, _FUNCTIONS):
                continue
            names = {getattr(decorator, "id", None) or getattr(decorator, "attr", None) for decorator in item.decorator_list}
            if not names & {"setter", "deleter"}:
                found.methods[item.name] = _Method(item.returns, bool(names & {"property", "cached_property"}))
            arguments = _arguments(item)
            if not arguments or "staticmethod" in names:
                continue
            imports = None
            annotations = {argument.arg: argument.annotation for argument in arguments if argument.annotation is not None}
            for part in _walk(item.body, (*_SCOPES, ast.ClassDef)):
                if not isinstance(part, (ast.Assign, ast.AnnAssign)):
                    continue
                for target in part.targets if isinstance(part, ast.Assign) else [part.target]:
                    if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == arguments[0].arg):
                        continue
                    if imports is None:
                        imports, _stars = _bindings(_walk(item.body))
                    found.fields.setdefault(target.attr, []).append(
                        _Fact(getattr(part, "annotation", None), part.value, imports, annotations))
        return found

    # ── imports ──────────────────────────────────────────────────────────────

    def _at(self, folder: str, parts: list[str]) -> str | None:
        base = "/".join([*([] if folder in ("", ".") else [folder]), *parts])
        for path in ([f"{base}.py"] if parts else []) + [f"{base}/__init__.py" if base else "__init__.py"]:
            if path in self.paths:
                return path
        return None

    def _package_roots(self) -> set[str]:
        """Folders with an `__init__.py` that files import from as if they had none. `import redis` beside a `redis.py`
        does not make one; `from telemetry.registry import x` below `app/` does."""
        if self._roots is None:
            self._roots = set()
            for path, entry in self.files.items():
                dotted = {bound[2] if bound[0] == "package" else bound[1] for bound in entry.imports.values()
                          if bound[0] != "from" or not bound[2]}
                for parts in (name.split(".") for name in dotted if "." in name):
                    if parts[0] in sys.stdlib_module_names or self._above(path, parts, packages=False):
                        continue
                    self._roots.update(folder for folder in self._folders(path) if folder in self._packages and self._at(folder, parts))
        return self._roots

    @staticmethod
    def _folders(path: str) -> list[str]:
        return [str(parent) for parent in PurePosixPath(path).parents]

    def _above(self, path: str, parts: list[str], *, packages: bool) -> str | None:
        """The module below the nearest folder above ``path`` from which Python can import."""
        for folder in self._folders(path):
            if (folder in self._packages) != packages or (packages and folder not in self._package_roots()):
                continue
            for source in _SOURCE_FOLDERS:
                found = self._at("/".join(part for part in ("" if folder == "." else folder, source) if part), parts)
                if found and found != path:
                    return found
        return None

    def module(self, name: str, path: str, level: int = 0) -> str | None:
        """The file of a module as ``path`` imports it."""
        parts = [part for part in name.split(".") if part]
        if level:
            folders = self._folders(path)
            return self._at(folders[level - 1], parts) if level <= len(folders) else None
        if not parts or parts[0] in sys.stdlib_module_names:
            return None
        key = (path, name)
        if key not in self._modules:
            self._modules[key] = self._above(path, parts, packages=False) or self._above(path, parts, packages=True)
        return self._modules[key]

    def _bound(self, bound: Any, path: str, hops: int = 0) -> Entity | None:
        """What an import statement of ``path`` binds a name to."""
        if bound[0] == "import":
            found = self.module(bound[1], path)
            return ("module", found) if found else None
        if bound[0] == "package":
            return bound
        _kind, module, level, name = bound
        source = self.module(module, path, level)
        if source:
            found = self._named(source, name, hops + 1)
            if found:
                return found
        inner = self.module(f"{module}.{name}" if module else name, path, level)
        return ("module", inner) if inner else None

    def _named(self, path: str, name: str, hops: int = 0) -> Entity | None:
        """What ``name`` is at the top of the module ``path``."""
        entry = self.files.get(path)
        if entry is None or hops > MAX_HOPS:
            return None
        if name in entry.functions or name in entry.classes:
            return ("def", path, name)
        if name in entry.imports:
            return self._bound(entry.imports[name], path, hops)
        if name in entry.variables:
            return "variable", path, name
        for module, level in entry.stars:
            source = self.module(module, path, level)
            found = self._named(source, name, hops + 1) if source and not name.startswith("_") else None
            if found:
                return found
        return None

    # ── names and types ──────────────────────────────────────────────────────

    def _entity(self, node: ast.AST | None, scope: _Scope, depth: int = 0) -> Entity | None:
        """The module, function or class that an expression names."""
        if depth > MAX_DEPTH:
            return None
        if isinstance(node, ast.Name):
            if node.id in scope.imports:
                return self._bound(scope.imports[node.id], scope.file)
            return None if node.id in scope.hidden else self._named(scope.file, node.id)
        if isinstance(node, ast.Attribute):
            owner = self._entity(node.value, scope, depth + 1)
            if owner and owner[0] == "module":
                found = self._named(owner[1], node.attr)
                if found or PurePosixPath(owner[1]).name != "__init__.py":
                    return found
                inner = self._at(str(PurePosixPath(owner[1]).parent), [node.attr])
                return ("module", inner) if inner else None
            if owner and owner[0] == "package":
                dotted = f"{owner[1]}.{node.attr}"
                inner = self.module(dotted, scope.file)
                if inner:
                    return ("module", inner)
                source = self.module(owner[1], scope.file)
                return self._named(source, node.attr) if source else ("package", dotted)
        return None

    def _is_class(self, entity: Entity | None) -> bool:
        return bool(entity) and entity[0] == "def" and entity[2] in self.files[entity[1]].classes

    def _annotated(self, node: ast.AST | None, scope: _Scope, depth: int = 0) -> tuple[str, str] | None:
        """The one class of the project that an annotation allows; `None` beside it does not count."""
        if node is None or depth > MAX_DEPTH:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                return self._annotated(ast.parse(node.value, mode="eval").body, scope, depth + 1)
            except (SyntaxError, ValueError, RecursionError):
                return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            sides = [side for side in (node.left, node.right) if not (isinstance(side, ast.Constant) and side.value is None)]
            return self._annotated(sides[0], scope, depth + 1) if len(sides) == 1 else None
        if isinstance(node, ast.Subscript):
            wrapper = getattr(node.value, "id", None) or getattr(node.value, "attr", None)
            if wrapper == "Optional":
                return self._annotated(node.slice, scope, depth + 1)
            if wrapper == "Annotated" and isinstance(node.slice, ast.Tuple) and node.slice.elts:
                return self._annotated(node.slice.elts[0], scope, depth + 1)
            return None
        found = self._entity(node, _Scope(scope.file, imports=scope.imports))
        return found[1:] if self._is_class(found) else None

    def order(self, file: str, name: str) -> list[tuple[str, str]]:
        """The class and its parents in the project, nearest first."""
        if (file, name) in self._orders:
            return self._orders[(file, name)]
        found: list[tuple[str, str]] = []
        waiting = [(file, name)]
        while waiting and len(found) < MAX_BASES:
            current = waiting.pop(0)
            if current in found:
                continue
            found.append(current)
            parents = [self._entity(base.value if isinstance(base, ast.Subscript) else base, _Scope(current[0]))
                       for base in self.files[current[0]].classes[current[1]].bases]
            waiting = [parent[1:] for parent in parents if self._is_class(parent)] + waiting
        self._orders[(file, name)] = found
        return found

    def _method(self, classes: Iterable[tuple[str, str]], name: str) -> tuple[str, str] | None:
        """The first class that defines the method."""
        return next(((file, cls) for file, cls in classes if name in self.files[file].classes[cls].methods), None)

    def _field(self, file: str, cls: str, name: str, depth: int) -> tuple[str, str] | None:
        """The class of an attribute, when everything assigned to it agrees."""
        key = (file, cls, name)
        if key not in self._known:
            self._known[key] = None                                     # an attribute that is built from itself
            for owner_file, owner in self.order(file, cls):
                entry = self.files[owner_file].classes[owner]
                if name in entry.fields:
                    self._known[key] = self._agreed(entry.fields[name], owner_file, owner, depth)
                    break
                method = entry.methods.get(name)
                if method:
                    self._known[key] = self._annotated(method.returns, _Scope(owner_file, owner)) if method.is_property else None
                    break
        return self._known[key]

    def _variable(self, file: str, name: str, depth: int) -> tuple[str, str] | None:
        """The class of a module's variable."""
        key = (file, name)
        if key not in self._known:
            self._known[key] = None
            self._known[key] = self._agreed(self.files[file].variables[name], file, None, depth)
        return self._known[key]

    def _agreed(self, facts: list[_Fact], file: str, cls: str | None, depth: int) -> tuple[str, str] | None:
        """The one class that every assignment gives. `None` does not count; an unknown value does."""
        types = set()
        for fact in facts:
            if fact.annotation is None and isinstance(fact.value, ast.Constant) and fact.value.value is None:
                continue
            scope = _Scope(file, cls, fact.imports, set(fact.parameters))
            if fact.annotation is not None:
                types.add(self._annotated(fact.annotation, scope))
                continue
            for name, annotation in fact.parameters.items():
                known = self._annotated(annotation, scope)
                if known:
                    scope.types[name] = known
            types.add(self._type(fact.value, scope, depth + 1))
        return types.pop() if len(types) == 1 else None

    def _type(self, node: ast.AST | None, scope: _Scope, depth: int = 0) -> tuple[str, str] | None:
        """The class of an expression's value."""
        if node is None or depth > MAX_DEPTH:
            return None
        if isinstance(node, ast.Name):
            if scope.self_name and node.id == scope.self_name and scope.cls:
                return scope.file, scope.cls
            if node.id in scope.types:
                return scope.types[node.id]
        if isinstance(node, ast.Attribute):
            owner = self._type(node.value, scope, depth + 1)
            if owner:
                return self._field(*owner, node.attr, depth + 1)
        if isinstance(node, (ast.Name, ast.Attribute)):
            entity = self._entity(node, scope)
            return self._variable(entity[1], entity[2], depth + 1) if entity and entity[0] == "variable" else None
        if isinstance(node, ast.Await):
            return self._type(node.value, scope, depth + 1)
        if isinstance(node, (ast.IfExp, ast.BoolOp)):
            sides = [node.body, node.orelse] if isinstance(node, ast.IfExp) else node.values
            types = {self._type(side, scope, depth + 1) for side in sides if not (isinstance(side, ast.Constant) and side.value is None)}
            return types.pop() if len(types) == 1 else None
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "cls" == scope.self_name and scope.cls:
                return scope.file, scope.cls
            entity = self._entity(node.func, scope)
            if self._is_class(entity):
                return entity[1:]
            if entity and entity[0] == "def":
                return self._annotated(self.files[entity[1]].functions[entity[2]], _Scope(entity[1]), depth + 1)
            if isinstance(node.func, ast.Attribute):
                owner = self._type(node.func.value, scope, depth + 1)
                source = self._method(self.order(*owner), node.func.attr) if owner else None
                if source:
                    returns = self.files[source[0]].classes[source[1]].methods[node.func.attr].returns
                    is_self = "Self" in (getattr(returns, "id", None), getattr(returns, "attr", None), getattr(returns, "value", None))
                    return owner if is_self else self._annotated(returns, _Scope(*source), depth + 1)
        return None

    # ── calls ────────────────────────────────────────────────────────────────

    def _scope_of(self, function: Any, file: str, cls: str | None) -> _Scope:
        scope = _Scope(file, cls)
        static = any(getattr(decorator, "id", None) == "staticmethod" for decorator in function.decorator_list)
        positional = [*function.args.posonlyargs, *function.args.args]
        if cls and positional and not static:
            scope.self_name = positional[0].arg
        body = [node for node in _walk(function.body) if isinstance(node, _BINDING)]
        scope.imports, _stars = _bindings(body)
        shared: set[str] = set()
        stores: dict[str, int] = {}                                       # how often each name gets a value
        for argument in _arguments(function):
            scope.hidden.add(argument.arg)
        for node in body:
            if isinstance(node, ast.Name):
                if not isinstance(node.ctx, ast.Load):
                    scope.hidden.add(node.id)
                    stores[node.id] = stores.get(node.id, 0) + 1
            elif isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
                scope.hidden.add(node.name)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                scope.hidden.add(node.name)
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
                scope.hidden.add(node.name)
            elif isinstance(node, ast.Global):
                shared.update(node.names)
            if isinstance(node, _SCOPES):
                for argument in _arguments(node):                         # another variable of the same name
                    scope.hidden.add(argument.arg)
                    stores[argument.arg] = stores.get(argument.arg, 0) + 1
        scope.hidden -= shared
        self._add_types(scope, function, _assignments(body), stores)
        return scope

    def _add_types(self, scope: _Scope, function: Any, assigned: list[tuple[str, ast.expr | None, ast.expr | None]],
                   stores: dict[str, int]) -> None:
        """The class of each parameter and variable, when everything that is stored in it agrees."""
        known: dict[str, set[Any]] = {}
        for argument in _arguments(function):
            known[argument.arg] = {self._annotated(argument.annotation, scope)}
        for arguments in (function.args.vararg, function.args.kwarg):
            if arguments:
                known[arguments.arg] = {None}
        seen: dict[str, int] = {}
        for name, annotation, value in assigned:
            seen[name] = seen.get(name, 0) + 1
            if isinstance(value, ast.Constant) and value.value is None and annotation is None:
                continue
            scope.types = {key: next(iter(types)) for key, types in known.items() if len(types) == 1 and None not in types}
            known.setdefault(name, set()).add(self._annotated(annotation, scope) if annotation is not None else self._type(value, scope))
        scope.types = {name: next(iter(types)) for name, types in known.items()
                       if len(types) == 1 and None not in types and stores.get(name, 0) == seen.get(name, 0)}

    def calls(self, function: Any, file: str, cls: str | None = None) -> list[Link]:
        """The calls in a function of the module, or in a method of the class ``cls``, nested functions included."""
        return self._links(function.body, self._scope_of(function, file, cls))

    def file_calls(self, tree: ast.Module, file: str) -> list[Link]:
        """The calls outside every function and method that has a chunk of its own: module code, class bodies, decorators
        and default values."""
        nodes: list[ast.AST] = []
        decorators: list[ast.expr] = []

        def outside(function: Any) -> None:
            decorators.extend(function.decorator_list)
            nodes.extend([*function.args.defaults, *(default for default in function.args.kw_defaults if default is not None)])

        for node in tree.body:
            if isinstance(node, _FUNCTIONS):
                outside(node)
            elif isinstance(node, ast.ClassDef):
                decorators.extend(node.decorator_list)
                nodes.extend(keyword.value for keyword in node.keywords)
                for item in node.body:
                    if isinstance(item, _FUNCTIONS):
                        outside(item)
                    else:
                        nodes.append(item)
            else:
                nodes.append(node)
        # Functions below `if` or `try` have no chunk; their names and parameters hide those of the module.
        wrapper = ast.parse("def module(): pass").body[0]
        wrapper.body = [ast.Expr(node) if isinstance(node, ast.expr) else node for node in nodes] or wrapper.body  # type: ignore[attr-defined]
        scope = self._scope_of(wrapper, file, None)
        scope.hidden -= {*self.files[file].functions, *self.files[file].classes} if file in self.files else set()
        scope.imports = {}                                                # the module's own imports apply
        return self._unique([*self._links(nodes, scope), *self._applied(decorators, scope)])

    def _applied(self, decorators: Iterable[ast.expr], scope: _Scope) -> Iterator[Link]:
        """A decorator is called with the function below it."""
        for decorator in decorators:
            if isinstance(decorator, ast.Call):
                yield from self._links([decorator], scope)
            else:
                yield from self._targets(decorator, scope, decorator.lineno)

    def _links(self, nodes: Iterable[ast.AST], scope: _Scope) -> list[Link]:
        found: list[Link] = []
        stack: list[tuple[ast.AST, _Scope]] = [(node, scope) for node in nodes]
        while stack:
            node, here = stack.pop()
            if isinstance(node, ast.Call):
                found.extend(self._targets(node.func, here, node.lineno))
            if isinstance(node, _FUNCTIONS):
                found.extend(self._applied((item for item in node.decorator_list if not isinstance(item, ast.Call)), here))
            inner = here
            if here.self_name and (isinstance(node, ast.ClassDef)
                                   or (isinstance(node, _SCOPES) and here.self_name in {argument.arg for argument in _arguments(node)})):
                inner = _Scope(here.file, None, here.imports, here.hidden, here.types)          # its `self` is another object
            stack.extend((child, inner) for child in ast.iter_child_nodes(node))
        return self._unique(found)

    @staticmethod
    def _unique(links: Iterable[Link]) -> list[Link]:
        """Each target once, at its first line."""
        first: dict[tuple, Link] = {}
        for link in sorted(links, key=lambda item: item.line):
            first.setdefault((link.kind, link.file, link.owner, link.name), link)
        return list(first.values())

    def _constructed(self, file: str, name: str, line: int) -> Iterator[Link]:
        """A class that is called, and the ``__init__`` that this runs."""
        yield Link("new", file, name, None, line)
        source = self._method(self.order(file, name), "__init__")
        if source:
            yield Link("method_call", source[0], "__init__", source[1], line)

    def _targets(self, func: ast.AST, scope: _Scope, line: int) -> Iterator[Link]:
        """What calling ``func`` reaches in the project."""
        if isinstance(func, ast.Name) and func.id == "cls" == scope.self_name and scope.cls:
            yield from self._constructed(scope.file, scope.cls, line)
            return
        entity = self._entity(func, scope)
        if self._is_class(entity):
            yield from self._constructed(entity[1], entity[2], line)
            return
        if entity:
            if entity[0] == "def":
                yield Link("function_call", entity[1], entity[2], None, line)
            return
        if not isinstance(func, ast.Attribute):
            return
        value = func.value
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "super" and scope.cls:
            classes = self.order(scope.file, scope.cls)[1:]
        else:
            owner = self._type(value, scope)
            if owner is None:
                named = self._entity(value, scope)                       # Class.method()
                owner = named[1:] if self._is_class(named) else None
            classes = self.order(*owner) if owner else []
        source = self._method(classes, func.attr)
        if source:
            yield Link("method_call", source[0], func.attr, source[1], line)

    def parents(self, file: str, name: str) -> list[tuple[str, str]]:
        """The direct base classes that the project defines."""
        found = [self._entity(base.value if isinstance(base, ast.Subscript) else base, _Scope(file)) for base in self.files[file].classes[name].bases]
        return [parent[1:] for parent in found if self._is_class(parent)]


def read_all(files: Iterable[str], read: Callable[[str], ast.Module | None]) -> ProjectLinks:
    """The first reading of every file. ``read`` gives a file's tree, or None when it cannot be parsed."""
    links = ProjectLinks(files)
    for path in sorted(links.paths):
        tree = read(path)
        if tree is not None:
            links.add(path, tree)
    return links
