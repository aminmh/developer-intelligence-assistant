"""Build the UI map of an Angular, React, or Vue project.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 2).

The UI map answers "where is this screen built and what does it depend on":

    route -> component -> child components -> stores -> HTTP calls

Extraction is static and heuristic. It reads syntax, not types, so it finds the
common patterns of each framework and says what it could not resolve instead of
guessing: a route whose component cannot be resolved keeps ``file: None``, and
an HTTP call whose address is built at run time keeps ``url: None``.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
from pathlib import Path
from typing import Any, Iterable

from projects.ui_source.component_interface import angular_interface, react_interface, slots, svelte_interface, vue_interface
from projects.ui_source.field_reads import (
    FieldFlow, function_key, path_text, response_type, template_reads, type_shape, wrapper_of,
)
from projects.ui_source.parsing import (
    GRAMMARS, Parsed, build_address, build_url, call_arguments, call_name, enclosing_symbol, field, object_keys, object_pairs,
    parse_file, string_value, text, unwrap, url_parts, walk,
)
from projects.ui_source.workspace import Membership, nearest, workspace_apps

EXTRACTOR_VERSION = 22
MAX_FILES = 5000
MAX_FILE_BYTES = 1_000_000
MAX_ITEMS = 5000
_REACH_DEPTH = 6

SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "coverage", ".next", ".nuxt", ".output", ".angular",
             ".cache", "tmp", "temp", "out", "storybook-static", "__tests__", "__mocks__", "e2e", "cypress"}
_SKIP_FILE = re.compile(r"\.(spec|test|stories|d)\.[cm]?[jt]sx?$|\.config\.[cm]?[jt]s$")
_SOURCE_SUFFIXES = (*GRAMMARS, ".vue", ".svelte")
_RESOLVE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".vue", ".mjs", ".mts")

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_HTTP_FUNCTIONS = {"fetch", "$fetch", "useFetch", "useLazyFetch", "axios", "ky", "ofetch"}
# The object a `.get(...)`/`.post(...)` call is made on must look like an HTTP client,
# so `map.get(key)` and `params.delete(name)` are not mistaken for requests.
_HTTP_CLIENT = re.compile(r"^(\$?axios\w*|\$?https?|\w*http(client)?|\$?api\w*|\w*api|\w*client|ky|\$fetch|ofetch|request|instance)$",
                          re.IGNORECASE)
_ROUTE_KEYS = {"component", "element", "Component", "loadComponent", "loadChildren", "children", "redirectTo",
               "redirect", "components", "lazy"}
_STORE_CALLS = {"defineStore": "pinia", "createSlice": "redux", "configureStore": "redux", "createStore": "store",
                "createContext": "context", "createFeature": "ngrx", "createReducer": "ngrx"}
# Recognition by import origin (spec ui-map-js-ts-facts): (package, exported name) pairs.
_CLIENT_EXPORTS = {("axios", "default"), ("ky", "default"), ("ofetch", "ofetch"), ("ofetch", "$fetch"),
                   ("@angular/common/http", "HttpClient")}
_STORE_FACTORIES = {
    ("pinia", "defineStore"): "pinia", ("@reduxjs/toolkit", "createSlice"): "redux",
    ("@reduxjs/toolkit", "configureStore"): "redux", ("redux", "createStore"): "redux", ("vuex", "createStore"): "store",
    ("zustand", "create"): "zustand", ("react", "createContext"): "context", ("react-router", "createContext"): "context",
    ("react-router-dom", "createContext"): "context", ("@ngrx/store", "createFeature"): "ngrx",
    ("@ngrx/store", "createReducer"): "ngrx",
}
# `tags`, `articles/{slug}`, `articles?{qs}`: a relative endpoint, not a URL with a scheme or a placeholder-only value.
_RELATIVE_ENDPOINT = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_\-./{}]*(\?.*)?$")
_STORE_CLASSES = {("@tanstack/react-query", "QueryClient"): "query-client", ("@tanstack/vue-query", "QueryClient"): "query-client"}
# Route keys whose functions or classes run when the route is entered or left: Angular resolvers and guards,
# React Router data functions, Vue Router per-route guards.
_ROUTE_HOOKS = ("resolve", "canActivate", "canActivateChild", "canMatch", "canLoad", "canDeactivate", "loader", "action",
                "beforeEnter")
_TEMPLATE_TAG = re.compile(r"<([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)[\s/>]")
_FRAMEWORK_PACKAGES = (("angular", "@angular/core"), ("vue", "nuxt"), ("vue", "vue"), ("react", "next"), ("react", "react"),
                       ("svelte", "@sveltejs/kit"), ("svelte", "svelte"))
_META_FRAMEWORKS = {"nuxt": "nuxt", "next": "next", "@sveltejs/kit": "sveltekit"}
# What a stack decision may pick: the name of a reader -> how this file reads such an application.
READERS = {_META_FRAMEWORKS.get(package) or framework: (framework, _META_FRAMEWORKS.get(package))
           for framework, package in _FRAMEWORK_PACKAGES}


def _pascal(tag: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in tag.split("-")) if "-" in tag else tag


def _join_route(parent: str, path: str) -> str:
    if path.startswith("/"):
        joined = path
    else:
        joined = f"{parent.rstrip('/')}/{path}" if path else parent
    return "/" + re.sub(r"/+", "/", joined).strip("/")


# ── project discovery ────────────────────────────────────────────────────────

def strip_jsonc(raw: str) -> str:
    """JSON with comments (tsconfig, jsconfig) as plain JSON: ``//`` and ``/* */`` comments and trailing commas
    are dropped only outside strings, so ``"@app/*": ["src/*"]`` survives."""
    out: list[str] = []
    i, n = 0, len(raw)
    while i < n:
        char = raw[i]
        if char == '"':
            j = i + 1
            while j < n and raw[j] != '"':
                j += 2 if raw[j] == "\\" else 1
            out.append(raw[i:j + 1])
            i = j + 1
        elif raw.startswith("//", i):
            end = raw.find("\n", i)
            i = n if end < 0 else end
        elif raw.startswith("/*", i):
            end = raw.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif char == ",":
            j = i + 1
            while j < n and raw[j] in " \t\r\n":
                j += 1
            if j < n and raw[j] in "}]":
                i += 1
                continue
            if raw.startswith(("//", "/*"), j):  # a comment between the comma and the bracket
                rest = strip_jsonc(raw[j:]).lstrip()
                if rest[:1] in ("}", "]"):
                    i += 1
                    continue
            out.append(char)
            i += 1
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    for candidate in (raw, strip_jsonc(raw)):
        try:
            data = json.loads(candidate)
            return data if isinstance(data, dict) else {}
        except ValueError:
            continue
    return {}


def detect_framework(package_dir: Path) -> dict[str, Any] | None:
    """``{"framework", "meta_framework", "version"}`` from one package.json, or None."""
    data = _read_json(package_dir / "package.json")
    dependencies = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {}),
                    **(data.get("peerDependencies") or {})} if data else {}
    for framework, package in _FRAMEWORK_PACKAGES:
        if package in dependencies:
            core = {"angular": "@angular/core", "vue": "vue", "react": "react", "svelte": "svelte"}[framework]
            return {"framework": framework, "meta_framework": _META_FRAMEWORKS.get(package),
                    "version": str(dependencies.get(core) or dependencies[package])[:40],
                    "inertia": any(name.startswith("@inertiajs/") for name in dependencies)}
    return None


def app_for_reader(root: Path, folder: str, reader: str) -> dict[str, Any]:
    """The application in ``folder`` as :func:`find_apps` describes one, when its reader is already decided."""
    framework, meta_framework = READERS[reader]
    found = detect_framework(root / folder) or {}
    return {"root": folder, "framework": framework, "meta_framework": meta_framework,
            "version": found.get("version") if found.get("framework") == framework else None, "inertia": bool(found.get("inertia"))}


def find_apps(root: Path, max_depth: int = 3) -> list[dict[str, Any]]:
    """Front-end applications in a source tree: every package.json that depends on a supported framework."""
    apps = []
    for directory, dirs, names in os.walk(root):
        depth = len(Path(directory).relative_to(root).parts)
        dirs[:] = sorted(name for name in dirs if name.lower() not in SKIP_DIRS and not name.startswith("."))
        if depth >= max_depth:
            dirs[:] = []
        if "package.json" in names:
            found = detect_framework(Path(directory))
            if found:
                apps.append({"root": "" if depth == 0 else Path(directory).relative_to(root).as_posix(), **found})
    return apps


# ── per-file facts ───────────────────────────────────────────────────────────

class _File:
    def __init__(self, path: str) -> None:
        self.path = path
        self.imports: dict[str, list[str]] = {}       # specifier -> imported local names
        self.lazy_imports: list[str] = []
        self.constants: _Scope = _Scope(self)
        self.http_calls: list[dict[str, Any]] = []
        self.components: list[dict[str, Any]] = []
        self.stores: list[dict[str, Any]] = []
        self.models: list[dict[str, Any]] = []
        self.route_lists: list[tuple[int, list[dict[str, Any]]]] = []
        self.template = ""
        self.identifiers: set[str] = set()
        self.exports: set[str] = set()                # names this file declares and exports
        self.reexports: list[tuple[str, list[str] | None]] = []   # (specifier, names or None for `*`)
        # local name -> (module specifier, imported name: "default", "*", or the exported name); value imports only
        self.bindings: dict[str, tuple[str, str]] = {}
        # module-level `const` name -> (initializer node, the parsed block it belongs to)
        self.module_values: dict[str, tuple[Any, Parsed]] = {}
        # class field or constructor parameter property -> the import it was injected or typed from
        self.field_origins: dict[str, tuple[str, str]] = {}
        # top-level declaration -> what it references; see :class:`_Unit`
        self.units: dict[str, _Unit] = {}
        self.module_refs: set[tuple[str, str | None]] = set()   # statements outside any declaration
        self.default_export: str | None = None                  # `export default Name`
        self.bootstrap: list[str] = []                          # NgModule `bootstrap: [AppComponent]`
        self.env_vars: set[str] = set()                         # `process.env.X`, `import.meta.env.X`


class _Unit:
    """One top-level declaration and the names it references, so a request can be traced to the code that
    reaches it. A reference is ``(root, member)``: ``("listOrders", None)`` for a bare name,
    ``("ordersApi", "list")`` for a member, ``("this", "load")`` for a sibling method, and
    ``("this.orders", "get")`` for a member of an injected field. ``members`` holds the methods of a class
    or object literal, each with its own references; ``None`` when the declaration has no members.
    ``fields`` are a class's properties (reading one runs no method), ``bases`` the classes it extends."""

    __slots__ = ("refs", "members", "fields", "bases")

    def __init__(self) -> None:
        self.refs: set[tuple[str, str | None]] = set()
        self.members: dict[str, set[tuple[str, str | None]]] | None = None
        self.fields: set[str] = set()
        self.bases: list[str] = []


MAX_HOPS = 6  # steps through aliases, imports, and barrels before a value counts as unknown


class _Scope(dict):
    """A file's address constants: its own string literals and class fields, then module-level
    constants of this and other files, resolved through :class:`_Values` once all files are collected."""

    def __init__(self, owner: "_File") -> None:
        super().__init__()
        self.owner = owner
        self.values: _Values | None = None

    def get(self, key: str, default: Any = None) -> Any:
        if key in self:
            return self[key]
        found = self.values.text(self.owner, key) if self.values is not None else None
        return default if found is None else found


class _Values:
    """Follows a name to the value it stands for: module constants, imports, `import * as`, re-export
    barrels, and object members (`articlePaths.delete`), at most ``MAX_HOPS`` steps and never in a cycle."""

    def __init__(self, facts: dict[str, "_File"], resolver: "_Resolver") -> None:
        self.facts = facts
        self.resolver = resolver
        self._active: set[tuple[str, str]] = set()

    def target(self, file: "_File", name: str, hops: int = 0) -> tuple[Any, Parsed, "_File"] | None:
        """The value node a dotted name stands for, with its parsed block and file."""
        if hops > MAX_HOPS:
            return None
        head, *rest = name.split(".")
        found = self._head(file, head, rest, hops)
        if found is None:
            return None
        node, parsed, owner = found
        for part in rest:
            node = unwrap(node)
            if node is not None and node.type in ("identifier", "member_expression"):
                followed = self.target(owner, text(node, parsed.source), hops + 1)
                if followed is None:
                    return None
                node, parsed, owner = followed
                node = unwrap(node)
            if node is None or node.type != "object":
                return None
            member = object_pairs(node, parsed.source).get(part)
            if member is None:
                return None
            node = member
        node = unwrap(node)
        if node is not None and node.type in ("identifier", "member_expression"):   # an alias of another value
            return self.target(owner, text(node, parsed.source), hops + 1)
        return (node, parsed, owner) if node is not None else None

    def _head(self, file: "_File", head: str, rest: list[str], hops: int) -> tuple[Any, Parsed, "_File"] | None:
        if head in file.module_values:
            node, parsed = file.module_values[head]
            return node, parsed, file
        binding = file.bindings.get(head)
        if binding is None:
            return None
        specifier, imported = binding
        if imported == "*":                                  # `import * as paths` then `paths.home`
            if not rest:
                return None
            imported = rest.pop(0)
        if imported == "default":                            # default exports are not followed
            return None
        return self._export(self.resolver.resolve(specifier, file.path), imported, hops + 1)

    def _export(self, path: str | None, name: str, hops: int) -> tuple[Any, Parsed, "_File"] | None:
        owner = self.facts.get(path) if path else None
        if owner is None or hops > MAX_HOPS:
            return None
        if name in owner.module_values:
            node, parsed = owner.module_values[name]
            return node, parsed, owner
        if name in owner.bindings:                           # `import { x } from './a'; export { x }`
            return self.target(owner, name, hops + 1)
        for specifier, names in owner.reexports:             # barrels: `export * from './paths'`
            if names is None or name in names:
                found = self._export(self.resolver.resolve(specifier, owner.path), name, hops + 1)
                if found is not None:
                    return found
        return None

    def text(self, file: "_File", name: str) -> str | None:
        """The address text a name stands for, or None when it is not a string or cannot be followed."""
        key = (file.path, name)
        if key in self._active or len(self._active) > 4 * MAX_HOPS:
            return None
        self._active.add(key)
        try:
            found = self.target(file, name)
            if found is None:
                return None
            node, parsed, owner = found
            literal = string_value(node, parsed.source)
            if literal is not None:
                return literal
            if node.type in ("template_string", "binary_expression"):
                return build_address(node, parsed.source, owner.constants)
            return None
        finally:
            self._active.discard(key)

    def value(self, node: Any, parsed: Parsed, file: "_File") -> tuple[Any, Parsed, "_File"]:
        """A node as written, or the value it names when it is an identifier or member expression."""
        node = unwrap(node)
        if node is not None and node.type in ("identifier", "member_expression"):
            found = self.target(file, text(node, parsed.source))
            if found is not None:
                return found
        return node, parsed, file


def _value_of(node: Any, parsed: Parsed, facts: "_File") -> tuple[Any, Parsed, "_File"]:
    values = facts.constants.values
    return values.value(node, parsed, facts) if values is not None else (unwrap(node), parsed, facts)


def _path_text(node: Any, parsed: Parsed, facts: "_File") -> str | None:
    """A route path written as a literal, a template, or a constant from this or another file."""
    node = unwrap(node)
    if node is None:
        return None
    literal = string_value(node, parsed.source)
    if literal is not None:
        return literal
    if node.type in ("identifier", "member_expression"):
        return facts.constants.get(text(node, parsed.source))
    if node.type in ("template_string", "binary_expression"):
        return build_address(node, parsed.source, facts.constants)
    return None


def _is_children_value(array: Any, source: bytes) -> bool:
    """An array that is the `children:` of an object: it is read through that object, not on its own."""
    pair = array.parent
    if pair is None or pair.type != "pair" or field(pair, "key") is None:
        return False
    return text(field(pair, "key"), source).strip("'\"") == "children"


def _is_type_only(node: Any) -> bool:
    """`import type {...}` or `import { type X }`: erased at compile time, so it binds no runtime value."""
    return any(child.type == "type" for child in node.children)


def _import_bindings(node: Any, specifier: str, source: bytes) -> dict[str, tuple[str, str]]:
    """Local name -> (specifier, imported name) for one `import_statement`."""
    bindings: dict[str, tuple[str, str]] = {}
    if _is_type_only(node):
        return bindings
    clause = next((child for child in node.named_children if child.type == "import_clause"), None)
    for part in clause.named_children if clause is not None else ():
        if part.type == "identifier":                                   # import Default from 'x'
            bindings[text(part, source)] = (specifier, "default")
        elif part.type == "namespace_import":                           # import * as ns from 'x'
            local = next((c for c in part.named_children if c.type == "identifier"), None)
            if local is not None:
                bindings[text(local, source)] = (specifier, "*")
        elif part.type == "named_imports":                              # import { a, b as c } from 'x'
            for item in part.named_children:
                if item.type != "import_specifier" or _is_type_only(item):
                    continue
                name, alias = field(item, "name"), field(item, "alias")
                if name is not None:
                    bindings[text(alias or name, source)] = (specifier, text(name, source))
    return bindings


def _module_values(node: Any, parsed: Parsed, facts: _File) -> None:
    """Record the initializer of each module-level `const` in one top-level statement."""
    declaration = field(node, "declaration") if node.type == "export_statement" else node
    if declaration is None or declaration.type != "lexical_declaration":
        return
    if not any(child.type == "const" for child in declaration.children):
        return
    for declarator in declaration.named_children:
        if declarator.type != "variable_declarator":
            continue
        name, value = field(declarator, "name"), field(declarator, "value")
        if name is not None and name.type == "identifier" and value is not None:
            facts.module_values[text(name, parsed.source)] = (value, parsed)


def _export_names(node: Any, source: bytes) -> list[str]:
    names: list[str] = []
    for item in walk(node):
        if item.type == "export_specifier":
            target = field(item, "alias") or field(item, "name")
            if target is not None:
                names.append(text(target, source))
    return names


def _collect_imports(parsed: Parsed, facts: _File) -> None:
    for node in parsed.root.named_children:
        if node.type == "import_statement":
            specifier = string_value(field(node, "source"), parsed.source)
            if specifier:
                names = [text(n, parsed.source) for n in walk(node) if n.type == "identifier"]
                facts.imports.setdefault(specifier, []).extend(names)
                facts.bindings.update(_import_bindings(node, specifier, parsed.source))
        elif node.type in ("lexical_declaration", "variable_declaration", "export_statement"):
            _module_values(node, parsed, facts)
            source_node = field(node, "source") if node.type == "export_statement" else None
            reexport = string_value(source_node, parsed.source) if source_node is not None else None
            if reexport:                                  # `export * from './x'`: barrels link a path alias to the module
                facts.imports.setdefault(reexport, [])
                names = _export_names(node, parsed.source)
                facts.reexports.append((reexport, names or None))
            elif node.type == "export_statement":
                declaration = field(node, "declaration")
                name = field(declaration, "name") if declaration is not None else None
                if name is not None:
                    facts.exports.add(text(name, parsed.source))
                elif declaration is not None:
                    for declarator in walk(declaration):
                        if declarator.type == "variable_declarator" and field(declarator, "name") is not None:
                            facts.exports.add(text(field(declarator, "name"), parsed.source))
            for declarator in walk(node):
                if declarator.type != "variable_declarator":
                    continue
                name, value = field(declarator, "name"), field(declarator, "value")
                literal = string_value(unwrap(value), parsed.source) if value is not None else None
                if name is not None and literal is not None and len(literal) <= 300:
                    facts.constants[text(name, parsed.source)] = literal


def _import_specifier(node: Any, source: bytes) -> str | None:
    """The module of the first dynamic ``import('x')`` inside ``node``."""
    for item in walk(node):
        if item.type == "call_expression":
            function = field(item, "function")
            if function is not None and function.type == "import":
                arguments = call_arguments(item)
                if arguments:
                    return string_value(arguments[0], source)
    return None


def _body_keys(node: Any, parsed: Parsed) -> tuple[list[str] | None, bool]:
    """Keys of a request body written as an object literal, also inside ``JSON.stringify(...)``."""
    node = unwrap(node)
    if node is not None and node.type == "call_expression" and call_name(node, parsed.source) == ("JSON", "stringify"):
        arguments = call_arguments(node)
        node = arguments[0] if arguments else None
    return object_keys(node, parsed.source)


def _is_package(specifier: str, facts: _File) -> bool:
    """An import from an installed package rather than a project file (relative path or a resolvable alias)."""
    if specifier.startswith((".", "/")):
        return False
    values = facts.constants.values
    return values is None or values.resolver.resolve(specifier, facts.path) is None


def _import_origin(binding: tuple[str, str] | None, facts: _File, wanted: Any) -> str | None:
    """"match" when the binding is one of ``wanted``, "other" when it is another package's export, else None."""
    if binding is None:
        return None
    if binding in wanted:
        return "match"
    return "other" if _is_package(binding[0], facts) else None


def _callee_root(node: Any, source: bytes) -> str | None:
    """`axios` for `axios.create(...)` or `new axios.Axios()`: the leftmost name of a call or construction."""
    node = unwrap(node)
    while node is not None and node.type == "await_expression" and node.named_children:
        node = unwrap(node.named_children[0])
    callee = field(node, "function") if node is not None and node.type == "call_expression" else \
        field(node, "constructor") if node is not None and node.type == "new_expression" else None
    while callee is not None and callee.type == "member_expression":
        callee = field(callee, "object")
    return text(callee, source) if callee is not None and callee.type == "identifier" else None


def _client_origin(facts: _File, name: str) -> str | None:
    """Where a receiver name comes from: "match" for an HTTP client or an instance made from one, "other" for
    another package, None when it cannot be traced to a package (local code or a global)."""
    origin = _import_origin(facts.bindings.get(name), facts, _CLIENT_EXPORTS)
    if origin is not None:
        return origin
    values = facts.constants.values
    found = values.target(facts, name) if values is not None else \
        ((*facts.module_values[name], facts) if name in facts.module_values else None)
    if found is None:
        return None
    node, where, owner = found
    root = _callee_root(node, where.source)                     # `export const api = axios.create(...)`
    return _import_origin(owner.bindings.get(root), owner, _CLIENT_EXPORTS) if root else None


def _receiver_origin(target: str, facts: _File) -> str | None:
    """Origin of the object a request method is called on: `this.http`, `api`, `axios`."""
    parts = target.split(".")
    if parts[0] == "this":
        return _import_origin(facts.field_origins.get(parts[1]), facts, _CLIENT_EXPORTS) if len(parts) == 2 else None
    return _client_origin(facts, parts[0])


def _injected_fields(parsed: Parsed, facts: _File) -> None:
    """Class fields set with `inject(X)` and constructor parameter properties typed `X`, by X's import."""
    for node in walk(parsed.root):
        if node.type == "public_field_definition" and field(node, "name") is not None:
            value = unwrap(field(node, "value"))
            if value is None or value.type != "call_expression":
                continue
            _target, called = call_name(value, parsed.source)
            arguments = call_arguments(value)
            if called == "inject" and arguments and arguments[0].type == "identifier":
                binding = facts.bindings.get(text(arguments[0], parsed.source))
                if binding is not None:
                    facts.field_origins[text(field(node, "name"), parsed.source)] = binding
        elif node.type in ("required_parameter", "optional_parameter"):
            if not any(child.type == "accessibility_modifier" or child.type == "readonly" for child in node.children):
                continue                                         # only parameter properties become `this.x`
            pattern, annotation = field(node, "pattern"), field(node, "type")
            type_name = next((t for t in walk(annotation) if t.type == "type_identifier"), None) if annotation is not None else None
            if pattern is not None and pattern.type == "identifier" and type_name is not None:
                binding = facts.bindings.get(text(type_name, parsed.source))
                if binding is not None:
                    facts.field_origins[text(pattern, parsed.source)] = binding


_DECLARED_NAME = {"variable_declarator", "function_declaration", "generator_function_declaration", "class_declaration",
                  "abstract_class_declaration", "method_definition", "required_parameter", "optional_parameter",
                  "import_specifier", "namespace_import", "import_clause", "public_field_definition"}


def _refs(node: Any, source: bytes) -> set[tuple[str, str | None]]:
    """What the code under ``node`` references: bare names and ``object.member`` pairs (see :class:`_Unit`).
    ``inject(X)`` is not a use of ``X``: the field it fills is followed instead."""
    found: set[tuple[str, str | None]] = set()
    if node is None:
        return found
    for item in walk(node):
        kind = item.type
        if kind == "member_expression":
            target, member = field(item, "object"), field(item, "property")
            if target is None or member is None:
                continue
            name = text(member, source)
            if target.type == "this":
                parent = item.parent
                if parent is not None and parent.type == "member_expression" and field(parent, "object") is not None \
                        and field(parent, "object").id == item.id:
                    continue                                     # `this.orders.get`: recorded as ("this.orders", "get")
                found.add(("this", name))
                found.add((f"this.{name}", None))                # the field itself, used as a whole
            elif target.type == "identifier":
                found.add((text(target, source), name))
            elif target.type == "call_expression" and text(field(target, "function"), source) == "inject":
                arguments = call_arguments(target)                   # `inject(AuthService).isLoggedIn()`
                if arguments and arguments[0].type == "identifier":
                    found.add((text(arguments[0], source), name))
            elif target.type == "member_expression" and field(target, "object") is not None \
                    and field(target, "object").type == "this" and field(target, "property") is not None:
                found.add((f"this.{text(field(target, 'property'), source)}", name))
        elif kind in ("identifier", "shorthand_property_identifier"):
            parent = item.parent
            if parent is None:
                continue
            if parent.type == "member_expression" and field(parent, "object") is not None \
                    and field(parent, "object").id == item.id:
                continue
            if parent.type in _DECLARED_NAME and (field(parent, "name") is not None and field(parent, "name").id == item.id
                                                  or parent.type in ("required_parameter", "optional_parameter")):
                continue
            if parent.type == "arguments" and parent.parent is not None and parent.parent.type == "call_expression" \
                    and text(field(parent.parent, "function"), source) == "inject":
                continue
            found.add((text(item, source), None))
    return found


def _object_members(value: Any, source: bytes) -> dict[str, set[tuple[str, str | None]]] | None:
    """``{ list() {...}, get: (id) => ..., remove }``: each member with what it references."""
    value = unwrap(value)
    if value is None or value.type != "object":
        return None
    members: dict[str, set[tuple[str, str | None]]] = {}
    for item in value.named_children:
        if item.type == "pair" and field(item, "key") is not None:
            members[text(field(item, "key"), source).strip("'\"")] = _refs(field(item, "value"), source)
        elif item.type == "method_definition" and field(item, "name") is not None:
            members[text(field(item, "name"), source)] = _refs(item, source)
        elif item.type == "shorthand_property_identifier":
            members[text(item, source)] = {(text(item, source), None)}
    return members


def _units(parsed: Parsed, facts: _File) -> None:
    """Record each top-level declaration of one block as a :class:`_Unit`."""
    source = parsed.source
    for node in parsed.root.named_children:
        if node.type == "import_statement":
            continue
        declaration = node
        if node.type == "export_statement":
            declaration = field(node, "declaration")
            is_default = any(child.type == "default" for child in node.children)
            if declaration is None:
                value = field(node, "value")
                if is_default and value is not None and value.type == "identifier":
                    facts.default_export = text(value, source)
                elif value is not None:
                    facts.module_refs |= _refs(value, source)
                continue
            if is_default and field(declaration, "name") is not None:
                facts.default_export = text(field(declaration, "name"), source)
        kind = declaration.type
        if kind in ("function_declaration", "generator_function_declaration") and field(declaration, "name") is not None:
            unit = facts.units.setdefault(text(field(declaration, "name"), source), _Unit())
            unit.refs |= _refs(declaration, source)
        elif kind in ("class_declaration", "abstract_class_declaration") and field(declaration, "name") is not None:
            unit = facts.units.setdefault(text(field(declaration, "name"), source), _Unit())
            unit.members = unit.members or {}
            # Decorators are metadata: `providers: [X]` or `imports: [M]` calls nothing of X or M.
            for heritage in (c for c in declaration.named_children if c.type == "class_heritage"):
                for clause in (c for c in heritage.named_children if c.type == "extends_clause"):
                    unit.bases += [text(v, source) for v in clause.named_children if v.type == "identifier"]
            for member in (field(declaration, "body").named_children if field(declaration, "body") is not None else ()):
                name = field(member, "name")
                if member.type == "method_definition" and name is not None and text(name, source) != "constructor":
                    unit.members[text(name, source)] = _refs(member, source)
                    continue
                if member.type == "public_field_definition" and name is not None:
                    unit.fields.add(text(name, source))
                elif member.type == "method_definition":         # constructor parameter properties are fields too
                    for parameter in walk(member):
                        if parameter.type in ("required_parameter", "optional_parameter") and any(
                                c.type in ("accessibility_modifier", "readonly") for c in parameter.children):
                            pattern = field(parameter, "pattern")
                            if pattern is not None and pattern.type == "identifier":
                                unit.fields.add(text(pattern, source))
                unit.refs |= _refs(member, source)               # field initializers and the constructor always run
        elif kind in ("lexical_declaration", "variable_declaration"):
            for declarator in declaration.named_children:
                if declarator.type != "variable_declarator":
                    continue
                name, value = field(declarator, "name"), field(declarator, "value")
                if name is None or name.type != "identifier":
                    facts.module_refs |= _refs(value, source)    # `const { a } = useThing()`
                    continue
                unit = facts.units.setdefault(text(name, source), _Unit())
                members = _object_members(value, source)
                if members is not None:
                    unit.members = {**(unit.members or {}), **members}
                else:
                    unit.refs |= _refs(value, source)
        else:
            facts.module_refs |= _refs(declaration, source)


def _store_call(target: str, name: str, facts: _File, uses_zustand: bool) -> tuple[str | None, str | None]:
    """(store kind, origin) of a call that creates a store, or (None, None)."""
    if target:                                                  # React.createContext, toolkit.createSlice
        binding = facts.bindings.get(target.split(".")[0])
        if binding is not None and binding[1] in ("*", "default"):
            key = (binding[0], name)
            if key in _STORE_FACTORIES:
                return _STORE_FACTORIES[key], "import"
            if _is_package(binding[0], facts):
                return None, None
        if binding is None and target in ("Vuex", "React", "toolkit") and name in _STORE_CALLS:
            return _STORE_CALLS[name], "name"
        return None, None
    binding = facts.bindings.get(name)
    origin = _import_origin(binding, facts, _STORE_FACTORIES)
    if origin == "match":
        return _STORE_FACTORIES[binding], "import"
    if origin == "other":
        return None, None                                       # traced to a package that makes no stores
    if name in _STORE_CALLS:
        return _STORE_CALLS[name], "name"
    if name == "create" and uses_zustand:
        return "zustand", "name"
    return None, None


def _has_spread(arguments: list[Any], parsed: Parsed) -> bool:
    """Whether the first of these is an object literal with a spread, which may hold any option."""
    return bool(arguments) and unwrap(arguments[0]).type == "object" and not object_keys(arguments[0], parsed.source)[1]


def _http_call(node: Any, parsed: Parsed, facts: _File) -> None:
    target, name = call_name(node, parsed.source)
    arguments = call_arguments(node)
    method, url_node, client = None, None, target or name
    body_node, options = None, {}
    origin = "name"
    options_seen = True  # False when a config argument exists but is not an object literal
    method_unknown = False  # the code decides the method at run time; `method` then only holds the usual default
    if not target and name in _HTTP_FUNCTIONS and arguments:
        traced = _import_origin(facts.bindings.get(name), facts, _CLIENT_EXPORTS)
        if traced == "other":
            return                                              # e.g. a `ky` from another package
        origin = "import" if traced == "match" else "name"
        config = object_pairs(arguments[0], parsed.source)
        if config and "url" in config:                       # axios({url, method, params, data})
            url_node, options = config["url"], config
        else:
            url_node = arguments[0]
            if len(arguments) > 1:
                options = object_pairs(arguments[1], parsed.source)
                options_seen = unwrap(arguments[1]).type == "object"
        method_node = options.get("method")
        written = string_value(unwrap(method_node), parsed.source) if method_node is not None else None
        method = written or "GET"
        given = arguments[:1] if config and "url" in config else arguments[1:]
        method_unknown = written is None and (method_node is not None or not options_seen or _has_spread(given, parsed))
        body_node = options.get("body") or options.get("data")
    elif target and name.lower() in HTTP_METHODS and arguments:
        receiver = _receiver_origin(target, facts)
        if receiver == "other" or (receiver is None and not _HTTP_CLIENT.match(target.rsplit(".", 1)[-1])):
            return                                              # another package's object, or an untraced non-client name
        origin = "import" if receiver == "match" else "name"
        method, url_node = name, arguments[0]
        with_body = name.lower() in ("post", "put", "patch")
        if with_body and len(arguments) > 1:
            body_node = arguments[1]
        config_index = 2 if with_body else 1
        if len(arguments) > config_index:
            options = object_pairs(arguments[config_index], parsed.source)
            options_seen = unwrap(arguments[config_index]).type == "object"
    elif target and name == "request" and arguments:
        receiver = _receiver_origin(target, facts)
        if receiver == "other":
            return
        config = object_pairs(arguments[0], parsed.source)
        first = string_value(arguments[0], parsed.source)
        address = (config.get("url") or config.get("path")) if config else None
        named_client = receiver is None and _HTTP_CLIENT.match(target.rsplit(".", 1)[-1])
        if address is not None and "method" in config:
            # this.request({path, method}) of a generated client, or axios.request({url, method})
            origin = "import" if receiver == "match" else "shape"
            url_node, options = address, config
            written = string_value(unwrap(config.get("method")), parsed.source)
            method, method_unknown = written or "GET", written is None
            body_node = config.get("data") or config.get("body")
        elif receiver != "match" and not named_client:
            return
        elif address is not None:                               # axios.request({url}): GET
            origin = "import" if receiver == "match" else "name"
            url_node, options = address, config
            method, method_unknown = "GET", _has_spread(arguments[:1], parsed)
            body_node = config.get("data") or config.get("body")
        elif first and first.lower() in HTTP_METHODS and len(arguments) > 1:  # http.request('GET', url, options)
            origin = "import" if receiver == "match" else "name"
            method, url_node = first, arguments[1]
            if len(arguments) > 2:
                options = object_pairs(arguments[2], parsed.source)
                options_seen = unwrap(arguments[2]).type == "object"
                body_node = options.get("body")
    if method is None or url_node is None:
        return
    url_node = unwrap(url_node)
    if url_node.type in ("arrow_function", "function_expression", "object", "array", "number", "true", "false"):
        return
    url, query, query_complete = build_url(url_node, parsed.source, facts.constants)
    if origin in ("import", "shape"):
        # A traced client resolves a path without a leading slash against its base URL (axios `defaults.baseURL`):
        # `axios.get('tags')`, `axios.get(`articles/${slug}`)`. Untraced names keep the slash rule, so
        # `map.get('key')` stays out.
        if url is None:
            address = build_address(url_node, parsed.source, facts.constants)
            if _RELATIVE_ENDPOINT.match(address):
                url, query, query_complete = url_parts("/" + address)
        elif _RELATIVE_ENDPOINT.match(url):
            url = "/" + url
    params_node = options.get("params") or options.get("query")
    if params_node is not None:
        keys, complete = object_keys(params_node, parsed.source)
        query = list(dict.fromkeys([*query, *(keys or [])]))
        query_complete = query_complete and keys is not None and complete
    body_keys, body_complete = _body_keys(body_node, parsed) if body_node is not None else (None, False)
    facts.http_calls.append({
        "method": method.upper(), **({"method_unknown": True} if method_unknown else {}), "url": url, "raw": text(url_node, parsed.source)[:200],
        "file": facts.path, "line": parsed.line(node), "symbol": enclosing_symbol(node, parsed.source),
        "client": client[:60], "origin": origin,
        # What the checker may rely on: names are trusted as complete only when every part was visible.
        "query": query, "query_complete": bool(query_complete and options_seen and url is not None),
        "has_body": body_node is not None, "body_keys": body_keys, "body_complete": bool(body_keys is not None and body_complete),
        "response_type": response_type(node, parsed.source)[0],
        # Kept until field reads are traced (see `_FieldTrace`), then removed.
        "_node": node, "_parsed": parsed, "_angular": _is_angular_client(target, facts),
        "_response_array": response_type(node, parsed.source)[1],
    })


def _class_fields(parsed: Parsed, facts: _File) -> None:
    """Class fields that hold address text, so calls that read them resolve.

    ``static readonly GetOrderPath = '/api/orders/{id}'`` is stored as ``OrderService.GetOrderPath`` (how
    generated ng-openapi-gen services refer to it) and ``baseUrl = API + '/orders/'`` as ``this.baseUrl``.
    A part that cannot be read (another file's constant) stays a ``{placeholder}``.
    """
    for node in walk(parsed.root):
        if node.type != "class_declaration" or field(node, "name") is None or field(node, "body") is None:
            continue
        class_name = text(field(node, "name"), parsed.source)
        for member in field(node, "body").named_children:
            name, value = field(member, "name"), field(member, "value")
            if member.type != "public_field_definition" or name is None or value is None:
                continue
            if unwrap(value).type not in ("string", "template_string", "binary_expression", "member_expression",
                                          "identifier"):
                continue
            address = build_address(value, parsed.source, facts.constants)
            if "/" not in address:
                continue
            static = any(child.type == "static" for child in member.children)
            facts.constants[f"{class_name}.{text(name, parsed.source)}" if static else f"this.{text(name, parsed.source)}"] = address


def _request_builder(node: Any, parsed: Parsed, facts: _File) -> None:
    """``new RequestBuilder(this.rootUrl, OrderService.GetOrderPath, 'get')``: a call in an ng-openapi-gen service."""
    constructor = field(node, "constructor")
    if constructor is None or text(constructor, parsed.source) != "RequestBuilder":
        return
    arguments = call_arguments(node)
    method = string_value(unwrap(arguments[2]), parsed.source) if len(arguments) >= 3 else None
    if not method or method.lower() not in HTTP_METHODS:
        return
    url, query, _complete = build_url(unwrap(arguments[1]), parsed.source, facts.constants)
    facts.http_calls.append({
        "method": method.upper(), "url": url, "raw": text(arguments[1], parsed.source)[:200],
        "file": facts.path, "line": parsed.line(node), "symbol": enclosing_symbol(node, parsed.source),
        "client": "RequestBuilder", "origin": "name",
        # Parameters and the body are added later through rb.query()/rb.body(); they are not read here.
        "query": query, "query_complete": False,
        "has_body": method.lower() in ("post", "put", "patch"), "body_keys": None, "body_complete": False,
        "response_type": None, "_node": _request_of_builder(node, parsed), "_parsed": parsed, "_angular": False,
    })


def _request_of_builder(node: Any, parsed: Parsed) -> Any:
    """The `this.http.request(rb.build(...))` call a request builder feeds, in the same method."""
    method = node.parent
    while method is not None and method.type not in ("method_definition", "function_declaration", "arrow_function"):
        method = method.parent
    for item in walk(method) if method is not None else ():
        if item.type == "call_expression" and call_name(item, parsed.source)[1] == "request" \
                and "build" in text(item, parsed.source):
            return item
    return node


def _is_angular_client(target: str, facts: _File) -> bool:
    """`this.http.get(...)` on an injected Angular `HttpClient`: its result is the body itself."""
    parts = target.split(".")
    origin = facts.field_origins.get(parts[1]) if parts[0] == "this" and len(parts) == 2 else facts.bindings.get(parts[0])
    return origin == ("@angular/common/http", "HttpClient")


class _FieldTrace:
    """Field reads of every request: in the file that makes it, then in the callers of each function that
    returns its result, repeated until no new caller turns up (a service method returning another's result)."""

    MAX_ROUNDS = 6

    def __init__(self, facts: dict[str, "_File"], parsed_blocks: dict[str, list[Parsed]], resolver: "_Resolver",
                 defining_files: Any) -> None:
        self.facts, self.parsed_blocks, self.resolver, self.defining_files = facts, parsed_blocks, resolver, defining_files
        self.reads: dict[int, list[dict[str, Any]]] = {}
        self.incomplete: set[tuple[str, int]] = set()
        # (file, property or top-level name) -> (request id, state) it holds, for template reads
        self.assigned: dict[tuple[str, str], set[tuple[int, tuple]]] = {}
        # (file, owner, member) -> request id -> states of the value that function returns
        self.returns: dict[tuple[str, str, str | None], dict[int, set]] = {}

    def run(self, http_calls: list[dict[str, Any]]) -> None:
        for call in http_calls:
            node, parsed, angular = call.pop("_node", None), call.pop("_parsed", None), call.pop("_angular", False)
            if node is not None and parsed is not None:
                self._flow(call["id"], call["file"], parsed).follow(node, (), wrapper_of(call, angular))
        if not self.returns:
            return
        callers = [(path, parsed, node, keys) for path, blocks in self.parsed_blocks.items() for parsed in blocks
                   for node in walk(parsed.root) if node.type == "call_expression"
                   for keys in [self._callee_keys(node, parsed, self.facts[path])] if keys]
        done: set[tuple[int, int, tuple]] = set()
        for _round in range(self.MAX_ROUNDS):
            fresh = False
            for index, (path, parsed, node, keys) in enumerate(callers):
                for key in keys:
                    for call_id, states in list(self.returns.get(key, {}).items()):
                        for state in list(states):
                            if (index, call_id, state) in done:
                                continue
                            done.add((index, call_id, state))
                            fresh = True
                            self._flow(call_id, path, parsed).follow(node, *state)
            if not fresh:
                break

    def _flow(self, call_id: int, file: str, parsed: Parsed, source: str = "code", owner: str | None = None) -> FieldFlow:
        found = self.reads.setdefault(call_id, [])

        def record(path: tuple[str, ...], at: Any) -> None:
            found.append({"call": call_id, "path": path_text(path), "file": file, "line": parsed.line(at), "source": source,
                          **({"_owner": owner} if owner else {})})

        def assigned(name: str, state: tuple) -> None:
            self.assigned.setdefault((file, name), set()).add((call_id, state))

        def returned(function: Any, state: tuple) -> None:
            named = function_key(function, parsed.source)
            if named is not None:
                self.returns.setdefault((file, *named), {}).setdefault(call_id, set()).add(state)

        return FieldFlow(parsed, record, lambda: self.incomplete.add((file, call_id)), returned, assigned)

    def type_reads(self, component: dict[str, Any], reached: list[int], http_calls: list[dict[str, Any]]) -> None:
        """Reads of values the component's code types with a request's generic type: `(user: User) => user.name`."""
        file = component["file"]
        for call_id in dict.fromkeys(reached):
            name, array = http_calls[call_id].get("response_type"), http_calls[call_id].get("_response_array", False)
            if not name:
                continue
            for parsed in self.parsed_blocks.get(file, []):
                flow = self._flow(call_id, file, parsed, "type", component["id"])
                for node in walk(parsed.root):
                    annotation = field(node, "type") if node.type in (
                        "public_field_definition", "required_parameter", "optional_parameter", "variable_declarator") else None
                    shape = type_shape(text(annotation, parsed.source), name, array) if annotation is not None else None
                    if shape is None:
                        continue
                    if node.type == "public_field_definition":
                        flow._bind_field(text(field(node, "name"), parsed.source), shape, None, node, 0)
                        continue
                    pattern = field(node, "pattern") if node.type != "variable_declarator" else field(node, "name")
                    if pattern is None or pattern.type != "identifier":
                        continue
                    function = node.parent.parent if node.type != "variable_declarator" and node.parent is not None else None
                    scope = field(function, "body") if function is not None else FieldFlow._scope_of(node)
                    flow._bind_name(text(pattern, parsed.source), shape, None, scope, pattern.end_byte, 0)

    def template_reads(self, component: dict[str, Any], reached: list[int], markup: str, file: str, first_line: int) -> None:
        """Reads in the component's template of the properties and top-level names that hold a request's result."""
        reached_set = set(reached)
        for (owner_file, name), entries in list(self.assigned.items()):
            if owner_file != component["file"]:
                continue
            for call_id, state in entries:
                if call_id not in reached_set:
                    continue
                found = self.reads.setdefault(call_id, [])

                def record(path: tuple[str, ...], offset: int, call_id: int = call_id, found: list = found) -> None:
                    found.append({"call": call_id, "path": path_text(path), "file": file, "source": "template",
                                  "line": first_line + markup.count("\n", 0, offset), "_owner": component["id"]})

                template_reads(markup, name, state, record)

    # ── which function a call site calls ─────────────────────────────────────

    def _callee_keys(self, node: Any, parsed: Parsed, entry: "_File") -> list[tuple[str, str, str | None]]:
        function = field(node, "function")
        source = parsed.source
        if function is None:
            return []
        if function.type == "identifier":
            name = text(function, source)
            if name in entry.units:
                return [(entry.path, name, None)]
            binding = entry.bindings.get(name)
            return self._imported(entry, binding, None) if binding else []
        if function.type != "member_expression":
            return []
        target, member = field(function, "object"), text(field(function, "property"), source)
        if target is None:
            return []
        if target.type == "this":
            owner = node.parent
            while owner is not None and owner.type not in ("class_declaration", "abstract_class_declaration"):
                owner = owner.parent
            name = field(owner, "name") if owner is not None else None
            return self._class_keys(entry.path, text(name, source), member) if name is not None else []
        if target.type == "member_expression" and field(target, "object") is not None \
                and field(target, "object").type == "this":
            binding = entry.field_origins.get(text(field(target, "property"), source))
            return self._imported(entry, binding, member) if binding else []
        if target.type == "identifier":
            name = text(target, source)
            if name in entry.units:
                return self._class_keys(entry.path, name, member)
            binding = entry.bindings.get(name)
            if binding is None:
                return []
            if binding[1] == "*":                                # `import * as api`; `api.listOrders()`
                return self._imported(entry, (binding[0], member), None)
            return self._imported(entry, binding, member)
        if target.type == "call_expression" and text(field(target, "function"), source) == "inject":
            arguments = call_arguments(target)                   # `inject(OrdersService).list()`
            if arguments and arguments[0].type == "identifier":
                binding = entry.bindings.get(text(arguments[0], source))
                return self._imported(entry, binding, member) if binding else []
        return []

    def _imported(self, entry: "_File", binding: tuple[str, str], member: str | None) -> list[tuple[str, str, str | None]]:
        target = self.resolver.resolve(binding[0], entry.path)
        if target is None or target not in self.facts:
            return []
        name = self.facts[target].default_export if binding[1] == "default" else binding[1]
        if not name:
            return []
        return [key for file in self.defining_files(target, name) for key in self._class_keys(file, name, member)]

    def _class_keys(self, file: str, owner: str, member: str | None, depth: int = 0) -> list[tuple[str, str, str | None]]:
        """The function itself, and for a method, the same method in the classes it extends."""
        keys = [(file, owner, member)]
        entry = self.facts.get(file)
        unit = entry.units.get(owner) if entry is not None else None
        if member is None or unit is None or depth >= 3:
            return keys
        for base in unit.bases:
            if base in entry.units:
                keys += self._class_keys(file, base, member, depth + 1)
            elif base in entry.bindings:
                binding = entry.bindings[base]
                target = self.resolver.resolve(binding[0], file)
                if target is not None and target in self.facts:
                    for defining in self.defining_files(target, binding[1]):
                        keys += self._class_keys(defining, binding[1], member, depth + 1)
        return keys


def _unique_reads(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, result = set(), []
    for read in sorted(found, key=lambda r: (r["call"], r["path"], r["file"], r["line"], r["source"])):
        key = (read["call"], read["path"], read["file"], read["line"], read["source"])
        if key not in seen and read["path"]:
            seen.add(key)
            result.append({k: v for k, v in read.items() if k != "_owner"})
    return result


_FRAMEWORK_FILES = re.compile(
    r"(^|/)(app|pages)/(.*/)?(layout|template|loading|error|global-error|not-found|default|page)\.[jt]sx?$"
    r"|(^|/)pages/_(app|document)\.[jt]sx?$|(^|/)layouts/[^/]+\.vue$|(^|/)(app|error)\.vue$")
_DYNAMIC_TEMPLATE = re.compile(r"<component\b[^>]*\s(?::is|v-bind:is)\s*=|ngComponentOutlet|<svelte:component\b")
_DYNAMIC_CALLS = {"resolveComponent", "resolveDynamicComponent", "createComponent"}
_INERTIA_PAGE = re.compile(r"(^|/)[Pp]ages/")


_OUTLET_TAGS = {"router-outlet", "RouterView", "router-view", "Outlet", "NuxtPage", "nuxt-page"}
_LAYOUT_FILES = re.compile(r"(^|/)app/(.*/)?layout\.[jt]sx?$|(^|/)layouts/[^/]+\.vue$|(^|/)\+layout\.svelte$")


def _root_components(facts: dict[str, "_File"], by_file: dict[str, list[dict[str, Any]]], resolver: "_Resolver",
                     defining_files: Any) -> list[str]:
    """Ids of the bootstrapped root components: NgModule `bootstrap`, `bootstrapApplication(X)`, `createApp(X)`."""
    roots: list[str] = []
    for path, entry in facts.items():
        for name in entry.bootstrap:
            files = [path]
            binding = entry.bindings.get(name)
            if binding is not None:
                target = resolver.resolve(binding[0], path)
                files = (defining_files(target, binding[1]) or [target]) if target else []
            for file in files:
                for component in by_file.get(file, []):
                    wanted = name if binding is None or binding[1] in ("*", "default") else binding[1]
                    if (component["name"] == wanted or (binding is not None and binding[1] == "default")) \
                            and component["id"] not in roots:
                        roots.append(component["id"])
    return roots


def _same_app(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two routes or components can meet: in a workspace, only inside an application both are part of."""
    return "apps" not in one or "apps" not in other or bool(set(one["apps"]) & set(other["apps"]))


def _link_layouts(components: list[dict[str, Any]], routes: list[dict[str, Any]], container_components: dict[tuple, str],
                  route_parents: dict[tuple, tuple | None], roots: list[str]) -> None:
    """`layout_of` on each layout component and `layouts` on each route, from the routes nested under it. A
    bootstrapped root with an outlet wraps every route; a layout inside another component's template wraps
    the routes of the components that embed it."""
    by_id = {component["id"]: component for component in components}
    component_of = dict(container_components)
    parent_of = dict(route_parents)
    for route in routes:
        if route.get("_key") is not None:
            component_of.setdefault(route["_key"], route.get("component_id"))
            parent_of[route["_key"]] = route.get("_parent")
    for component in components:
        component["layout_of"] = []
    root_layouts = [root for root in roots if by_id.get(root, {}).get("layout")]
    for route in routes:
        layouts: list[str] = []
        for root in root_layouts:
            if not _same_app(by_id[root], route):             # another application's root is around its own routes only
                continue
            layouts.append(root)
            by_id[root]["layout_of"].append(route["path"])
        key, seen = route.get("_parent"), set()
        while key is not None and key not in seen:
            seen.add(key)
            owner = by_id.get(component_of.get(key) or "")
            if owner is not None and owner.get("layout") and owner["id"] not in layouts:
                layouts.append(owner["id"])
                if route["path"] not in owner["layout_of"]:
                    owner["layout_of"].append(route["path"])
            key = parent_of.get(key)
        # File-based layouts wrap the routes in their directory (Next.js `app/**/layout`, SvelteKit `+layout`).
        for component in components:
            if component.get("layout") and _LAYOUT_FILES.search(component["file"]) and route.get("kind") == "file" \
                    and (route.get("file") or "").startswith(posixpath.dirname(component["file"]) + "/") \
                    and component["id"] not in layouts:
                layouts.append(component["id"])
                component["layout_of"].append(route["path"])
        route["layouts"] = layouts
        route.pop("_key", None)
        route.pop("_parent", None)
    # A layout embedded in another component (`<app-sidebar>` holding the outlet) wraps what its embedders wrap,
    # or the routes they render.
    embedders: dict[str, list[str]] = {}
    for component in components:
        for child in component.get("uses") or []:
            embedders.setdefault(child, []).append(component["id"])
    def wrapped_by(owner: str, depth: int = 0) -> set[int]:
        """Positions of the routes a component's content wraps: its application's for a root, else its routes or its embedders'."""
        if owner in roots:
            return {index for index, route in enumerate(routes) if owner not in by_id or _same_app(by_id[owner], route)}
        found = {index for index, route in enumerate(routes) if owner in route["layouts"]} \
            or {index for index, route in enumerate(routes) if (route.get("component_id") or "") == owner}
        if not found and depth < 4:
            found = {index for parent in embedders.get(owner, []) for index in wrapped_by(parent, depth + 1)}
        return found

    for component in components:
        if not component.get("layout") or component["layout_of"]:
            continue
        for owner in embedders.get(component["id"], []):
            wrapped = wrapped_by(owner)
            for index, route in enumerate(routes):
                if index in wrapped and component["id"] not in route["layouts"]:
                    route["layouts"].append(component["id"])
                    component["layout_of"].append(route["path"])
    for component in components:
        component["layout_of"] = list(dict.fromkeys(component["layout_of"]))


def _mark_unused(components: list[dict[str, Any]], routes: list[dict[str, Any]], facts: dict[str, "_File"],
                 parsed_blocks: dict[str, list[Parsed]], templates: dict[str, str], resolver: "_Resolver",
                 defining_files: Any, app_root: Path, meta_framework: str | None, dynamic_inline: set[str],
                 template_tags: set[str], inertia: bool) -> str | None:
    """Set `unused` on components nothing reaches; return a note when dynamic loading makes that a candidate list."""
    used: set[str] = {route.get("component_id") for route in routes} | {route.get("redirect_component_id") for route in routes}
    used |= {child for component in components for child in component.get("uses") or []}
    # Code references (decorator metadata excluded), resolved to the (file, exported name) they import.
    referenced: set[tuple[str, str]] = set()
    for path, entry in facts.items():
        roots = {root for root, _member in entry.module_refs}
        for unit in entry.units.values():
            roots |= {root for root, _member in unit.refs}
            for member_refs in (unit.members or {}).values():
                roots |= {root for root, _member in member_refs}
        for name in entry.bootstrap:
            roots.add(name)
        for local in roots:
            if local in entry.units:
                referenced.add((path, local))
            binding = entry.bindings.get(local)
            if binding is None:
                continue
            target = resolver.resolve(binding[0], path)
            if target is None:
                continue
            if binding[1] == "default":
                referenced.add((target, "default"))
            elif binding[1] != "*":
                for file in defining_files(target, binding[1]) or [target]:
                    referenced.add((file, binding[1]))
    published: dict[str, bool | None] = {}                    # directory -> its package is published; None: no package.json

    def in_published_package(file: str) -> bool:
        """Whether the nearest package.json above ``file`` is a published package (not private, with an entry)."""
        directory = posixpath.dirname(file)
        while True:
            if directory not in published:
                manifest = app_root / directory / "package.json"
                data = _read_json(manifest) if manifest.exists() else None
                published[directory] = None if data is None else (
                    not data.get("private") and any(key in data for key in ("main", "module", "exports")))
            if published[directory] is not None:
                return bool(published[directory])
            if not directory:
                return False
            directory = posixpath.dirname(directory)

    for component in components:
        entry = facts.get(component["file"])
        name, file = component["name"], component["file"]
        reached = (component["id"] in used or (file, name) in referenced
                   or (component.get("selector") or "") in template_tags     # two components may share a selector
                   or (inertia and _INERTIA_PAGE.search(file) is not None)    # the back end renders pages by name
                   or ((file, "default") in referenced and (entry is None or entry.default_export in (None, name)
                                                           or component["kind"] == "vue"))
                   or bool(meta_framework and _FRAMEWORK_FILES.search(file))
                   or in_published_package(file))
        component["unused"] = not reached
    dynamic = sorted({path for path, entry in facts.items() if _DYNAMIC_TEMPLATE.search(entry.template or "")}
                     | {path for path, text_ in templates.items() if _DYNAMIC_TEMPLATE.search(text_)}
                     | dynamic_inline
                     | {path for path, blocks in parsed_blocks.items() for parsed in blocks for node in walk(parsed.root)
                        if node.type == "call_expression" and call_name(node, parsed.source)[1] in _DYNAMIC_CALLS})
    if dynamic and any(component["unused"] for component in components):
        shown = ", ".join(dynamic[:5]) + (f" and {len(dynamic) - 5} more" if len(dynamic) > 5 else "")
        return (f"Components are loaded dynamically in {shown}, so a component marked unused may still be "
                "loaded there. Treat unused as a list to check, not to delete.")
    return None


def _type_lookup(entry: "_File", facts: dict[str, "_File"], resolver: "_Resolver", defining_files: Any) -> Any:
    """Finds the properties of an interface or type alias by name: in the file, then through its imports
    (type-only imports included)."""
    def lookup(name: str) -> list[tuple[str, bool]] | None:
        for model in entry.models:
            if model["name"] == name:
                return [(p["name"], p["optional"]) for p in model["properties"]]
        for specifier, names in entry.imports.items():
            if name not in names:
                continue
            target = resolver.resolve(specifier, entry.path)
            for file in (defining_files(target, name) if target else []):
                for model in facts[file].models if file in facts else []:
                    if model["name"] == name:
                        return [(p["name"], p["optional"]) for p in model["properties"]]
        return None
    return lookup


# Top-level folders of CI and build tooling: the variables their scripts read are set by the pipeline, not by the
# environment the application is deployed to.
TOOLING_DIRS = {"tools", "tooling", "scripts", "script", "bin", "ci", ".ci", ".github", ".gitlab", ".circleci",
                ".husky", ".buildkite", ".devcontainer"}


def _env_vars(facts: dict[str, "_File"]) -> list[dict[str, Any]]:
    """Environment variables the application reads, with up to 5 files reading each; scripts in top-level tooling
    folders (`tools/`, `scripts/`, `.gitlab/`, ...) are left out."""
    files: dict[str, list[str]] = {}
    for path, entry in facts.items():
        if path.split("/", 1)[0].lower() in TOOLING_DIRS:
            continue
        for name in entry.env_vars:
            files.setdefault(name, []).append(path)
    return [{"name": name, "files": sorted(paths)[:5]} for name, paths in sorted(files.items())]


MAX_COUPLING_ROWS = 20
MAX_CYCLES = 50


def module_coupling(imports: dict[str, list[str]], files: list[str]) -> dict[str, Any]:
    """Fan-in and fan-out over resolved project imports (the 20 highest of each) and the import cycles, each in import
    order from its first file. Spec: @.archcore/frontend-assist/frontend-tool-reports.spec.md"""
    known = set(files)
    edges = {file: [target for target in imports.get(file, []) if target in known and target != file] for file in files}
    fan_in: dict[str, int] = {}
    for targets in edges.values():
        for target in targets:
            fan_in[target] = fan_in.get(target, 0) + 1

    def top(counts: dict[str, int]) -> list[dict[str, Any]]:
        ranked = sorted(((file, count) for file, count in counts.items() if count), key=lambda item: (-item[1], item[0]))
        return [{"file": file, "count": count} for file, count in ranked[:MAX_COUPLING_ROWS]]

    # Strongly connected components (iterative Tarjan): every component of two or more files holds a cycle.
    index_of: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []
    counter = 0
    for start in sorted(files):
        if start in index_of:
            continue
        work = [(start, 0)]
        while work:
            node, position = work.pop()
            if position == 0:
                index_of[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            children = edges[node]
            if position < len(children):
                work.append((node, position + 1))
                child = children[position]
                if child not in index_of:
                    work.append((child, 0))
                elif child in on_stack:
                    low[node] = min(low[node], index_of[child])
                continue
            if low[node] == index_of[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    components.append(component)
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
    cycles = []
    for component in components:
        members, first = set(component), min(component)
        ordered, current = [first], first
        while True:                                            # follow imports inside the component, in import order
            following = next((t for t in edges[current] if t in members and t not in ordered), None)
            if following is None:
                break
            ordered.append(following)
            current = following
        ordered += sorted(members - set(ordered))
        cycles.append(ordered)
    cycles.sort(key=lambda cycle: (len(cycle), cycle))
    return {"modules": len(files), "fan_in": top(fan_in), "fan_out": top({f: len(t) for f, t in edges.items()}),
            "cycles": cycles[:MAX_CYCLES], "cycles_total": len(cycles)}


def _modules_reached(path: str, imports: dict[str, list[str]], imported_files: Any, component_files: set[str]) -> set[str]:
    """The non-component modules a file imports, directly or through other modules."""
    reached, frontier = set(), [path]
    for _depth in range(_REACH_DEPTH):
        following = []
        for current in frontier:
            for edge in imports.get(current, []):
                for target in imported_files(current, edge):
                    if target not in reached and target not in component_files and target != path:
                        reached.add(target)
                        following.append(target)
        frontier = following
    return reached


def _templates_of(component: dict[str, Any], entry: "_File", templates: dict[str, str],
                  app_root: Path) -> list[tuple[str, str, int]]:
    """(markup, file, line of its first character) for each template of a component."""
    found: list[tuple[str, str, int]] = []
    inline = component.get("inline_template") or (entry.template if component["kind"] in ("vue", "svelte") else "")
    if inline:
        try:
            source = (app_root / component["file"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            source = ""
        index = source.find(inline)
        found.append((inline, component["file"], source.count("\n", 0, index) + 1 if index >= 0 else 1))
    if component.get("template_url"):
        url = posixpath.normpath(posixpath.join(posixpath.dirname(component["file"]), component["template_url"]))
        if url in templates:
            found.append((templates[url], url, 1))
    return found


def _model(node: Any, parsed: Parsed, facts: _File) -> None:
    """A TypeScript interface or object type alias: the shape the front end expects from the API."""
    name_node = field(node, "name")
    body = field(node, "body") if node.type == "interface_declaration" else field(node, "value")
    if name_node is None or body is None or body.type not in ("interface_body", "object_type"):
        return
    properties = []
    for member in body.named_children:
        if member.type != "property_signature":
            continue
        key = field(member, "name")
        if key is None:
            continue
        label = string_value(key, parsed.source) if key.type == "string" else text(key, parsed.source)
        head = text(member, parsed.source).split(":", 1)[0]
        if label:
            properties.append({"name": label[:120], "optional": head.rstrip().endswith("?")})
    if properties:
        facts.models.append({"name": text(name_node, parsed.source)[:120], "file": facts.path,
                             "line": parsed.line(node), "properties": properties[:200]})


def _route_component(value: Any, parsed: Parsed) -> dict[str, Any]:
    """What a route's component/element/loader value points to: a name and/or a lazily imported module."""
    value = unwrap(value)
    result: dict[str, Any] = {"component": None, "module": None, "lazy": False}
    if value is None:
        return result
    module = _import_specifier(value, parsed.source)
    if module:
        result.update(module=module, lazy=True)
        for item in walk(value):                               # import('./x').then(m => m.Name)
            if item.type == "member_expression" and field(item, "property") is not None:
                prop = text(field(item, "property"), parsed.source)
                if prop[:1].isupper():
                    result["component"] = prop
        return result
    if value.type == "identifier":
        result["component"] = text(value, parsed.source)
        return result
    for item in walk(value):                                   # element: <Page />
        if item.type in ("jsx_self_closing_element", "jsx_opening_element"):
            name = field(item, "name")
            if name is not None:
                result["component"] = text(name, parsed.source).split(".")[0]
                return result
    return result


def _route_hooks(pairs: dict[str, Any], source: bytes, file: str) -> list[tuple[str, str, frozenset]]:
    """``(kind, file, references)`` for each resolver, guard, or data function a route object names."""
    return [(key, file, frozenset(_refs(pairs[key], source))) for key in _ROUTE_HOOKS if pairs.get(key) is not None]


def _route_objects(array: Any, parsed: Parsed, prefix: str, seen: set[int], facts: "_File",
                   depth: int = 0, list_file: "_File | None" = None,
                   inherited: tuple = (), parent: tuple | None = None) -> list[dict[str, Any]]:
    """Routes of one route array; elements and `children` may be route objects declared in other files.
    ``list_file`` is the file whose route list this is; a route declared elsewhere records its own file.
    ``inherited`` are the resolvers and guards of the parent routes, which run for every child too."""
    routes: list[dict[str, Any]] = []
    seen.add(array.id)
    list_file = list_file or facts
    if depth > MAX_HOPS:
        return routes
    for element in array.named_children:
        obj, where, owner = _value_of(element, parsed, facts)
        if obj is None or obj.type != "object":
            continue
        pairs = object_pairs(obj, where.source)
        path = _path_text(pairs.get("path"), where, owner) if "path" in pairs else None
        if path is None and "index" in pairs and pairs.keys() & _ROUTE_KEYS:
            path = ""                                     # React Router `{ index: true }` renders at its parent's path
        if path is None and not ("children" in pairs and pairs.keys() & _ROUTE_KEYS):
            continue
        full = _join_route(prefix, path or "")
        target = next((pairs[key] for key in ("component", "Component", "element", "loadComponent", "lazy") if key in pairs), None)
        route = {"path": full, "segment": path or "", "group": array.id, "line": where.line(obj), "kind": "config", "children_module": None,
                 "redirect": string_value(unwrap(pairs.get("redirectTo") or pairs.get("redirect")), where.source),
                 **_route_component(target, where)}
        if owner is not list_file:
            route["defined_in"] = owner.path              # modules in this route resolve from the file that declares it
        route["hooks"] = (*inherited, *_route_hooks(pairs, where.source, owner.path))
        route["_key"], route["_parent"] = (owner.path, obj.id), parent
        if "loadChildren" in pairs:
            route["children_module"] = _import_specifier(pairs["loadChildren"], where.source)
            route["lazy"] = True
        if route["component"] or route["module"] or route["redirect"] or route["children_module"] or path is not None:
            routes.append(route)
        children, child_where, child_owner = _value_of(pairs.get("children"), where, owner)
        if children is not None and children.type == "array":
            routes.extend(_route_objects(children, child_where, full, seen, child_owner, depth + 1, list_file,
                                         route["hooks"], route["_key"]))
    return routes


def _is_route_array(array: Any, parsed: Parsed, facts: "_File", depth: int = 0) -> bool:
    """An array with a route object (`path` plus a route key), also nested under a path-less layout route."""
    if depth > 3:
        return False
    for element in array.named_children:
        obj, where, owner = _value_of(element, parsed, facts)
        if obj is None or obj.type != "object":
            continue
        pairs = object_pairs(obj, where.source)
        if not pairs.keys() & _ROUTE_KEYS:
            continue
        if "path" in pairs and _path_text(pairs["path"], where, owner) is not None:
            return True
        if "path" not in pairs and "children" in pairs:
            children, child_where, child_owner = _value_of(pairs["children"], where, owner)
            if children is not None and children.type == "array" and _is_route_array(children, child_where, child_owner, depth + 1):
                return True
    return False


def _jsx_attributes(element: Any, parsed: Parsed) -> dict[str, Any]:
    attributes = {}
    for child in element.named_children:
        if child.type == "jsx_attribute" and child.named_children:
            key = text(child.named_children[0], parsed.source)
            attributes[key] = child.named_children[1] if len(child.named_children) > 1 else None
    return attributes


def _jsx_routes(node: Any, parsed: Parsed, prefix: str, routes: list[dict[str, Any]], file: str = "",
                inherited: tuple = (), parent: tuple | None = None) -> None:
    """``<Route path="..." element={<X/>}>`` trees (React Router), with nested paths joined."""
    for child in node.named_children:
        hooks, key = inherited, parent
        opening = child if child.type == "jsx_self_closing_element" else (
            field(child, "open_tag") or next((c for c in child.named_children if c.type == "jsx_opening_element"), None)
        ) if child.type == "jsx_element" else None
        next_prefix = prefix
        if opening is not None and field(opening, "name") is not None and text(field(opening, "name"), parsed.source) == "Route":
            attributes = _jsx_attributes(opening, parsed)
            path = string_value(attributes.get("path"), parsed.source) if attributes.get("path") is not None else None
            target = attributes.get("element") or attributes.get("component") or attributes.get("Component")
            next_prefix = _join_route(prefix, path or "")
            values = {key: unwrap(value) for key, value in attributes.items() if value is not None}
            values = {key: next((c for c in value.named_children), value) if value.type == "jsx_expression" else value
                      for key, value in values.items()}
            hooks = (*inherited, *_route_hooks(values, parsed.source, file))
            key = (file, opening.id)
            if path is not None or target is not None:
                routes.append({"path": next_prefix, "line": parsed.line(opening), "kind": "config",
                               "children_module": None, "redirect": None, "hooks": hooks, "_key": key, "_parent": parent,
                               **_route_component(target, parsed)})
        _jsx_routes(child, parsed, next_prefix, routes, file, hooks, key)


def _decorator_class(decorator: Any) -> Any:
    parent = decorator.parent
    if parent is None:
        return None
    if parent.type in ("class_declaration", "abstract_class_declaration"):
        return parent
    return next((c for c in parent.named_children if c.type in ("class_declaration", "abstract_class_declaration")), None)


def _has_jsx(node: Any) -> bool:
    return any(item.type in ("jsx_element", "jsx_self_closing_element", "jsx_fragment") for item in walk(node))


def _jsx_names(node: Any, parsed: Parsed) -> list[str]:
    names = []
    for item in walk(node):
        if item.type in ("jsx_self_closing_element", "jsx_opening_element"):
            name = field(item, "name")
            if name is not None:
                tag = text(name, parsed.source).split(".")[0]
                if tag[:1].isupper() and tag not in names:
                    names.append(tag)
    return names


def _scan(parsed: Parsed, facts: _File, framework: str, imports_collected: bool = False) -> None:
    """Recognize one parsed block. ``build_ui_map`` collects imports and constants of every file first
    (``imports_collected``), so values from other files resolve during the scan."""
    if not imports_collected:
        _collect_imports(parsed, facts)
    _class_fields(parsed, facts)
    _injected_fields(parsed, facts)
    _units(parsed, facts)
    seen_arrays: set[int] = set()
    uses_zustand = any("zustand" in specifier for specifier in facts.imports)
    for node in walk(parsed.root):
        kind = node.type
        if kind in ("identifier", "type_identifier"):
            facts.identifiers.add(text(node, parsed.source))
        elif kind in ("member_expression", "subscript_expression") and field(node, "object") is not None \
                and text(field(node, "object"), parsed.source) in ("process.env", "import.meta.env"):
            name = text(field(node, "property"), parsed.source) if kind == "member_expression" \
                else string_value(field(node, "index"), parsed.source)
            if name and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                facts.env_vars.add(name)
        elif kind in ("interface_declaration", "type_alias_declaration"):
            _model(node, parsed, facts)
        elif kind == "call_expression":
            function = field(node, "function")
            if function is not None and function.type == "import":
                arguments = call_arguments(node)
                specifier = string_value(arguments[0], parsed.source) if arguments else None
                if specifier:
                    facts.lazy_imports.append(specifier)
                continue
            _http_call(node, parsed, facts)
            target, name = call_name(node, parsed.source)
            if name in ("bootstrapApplication", "createApp"):          # the application's root component
                first = call_arguments(node)[:1]
                if first and first[0].type == "identifier":
                    facts.bootstrap.append(text(first[0], parsed.source))
            store_kind, store_origin = _store_call(target, name, facts, uses_zustand)
            if store_kind:
                owner = enclosing_symbol(node, parsed.source).split(".")[0]
                arguments = call_arguments(node)
                label = owner or (string_value(arguments[0], parsed.source) if arguments else None) or name
                facts.stores.append({"name": label, "kind": store_kind, "file": facts.path, "line": parsed.line(node),
                                     "origin": store_origin})
        elif kind == "new_expression":
            constructor = field(node, "constructor")
            binding = facts.bindings.get(text(constructor, parsed.source)) if constructor is not None else None
            if binding in _STORE_CLASSES:                       # export const queryClient = new QueryClient()
                owner = enclosing_symbol(node, parsed.source).split(".")[0]
                facts.stores.append({"name": owner or binding[1], "kind": _STORE_CLASSES[binding], "file": facts.path,
                                     "line": parsed.line(node), "origin": "import"})
            elif framework == "angular":
                _request_builder(node, parsed, facts)
            elif text(node, parsed.source).startswith("new Vuex.Store"):
                owner = enclosing_symbol(node, parsed.source).split(".")[0]
                vuex = facts.bindings.get("Vuex")
                facts.stores.append({"name": owner or "store", "kind": "store", "file": facts.path, "line": parsed.line(node),
                                     "origin": "import" if vuex is not None and vuex[0] == "vuex" else "name"})
        elif (kind == "array" and node.id not in seen_arrays and not _is_children_value(node, parsed.source)
              and _is_route_array(node, parsed, facts)):
            facts.route_lists.append((parsed.line(node), _route_objects(node, parsed, "", seen_arrays, facts)))
        elif kind == "decorator" and framework == "angular":
            call = next((c for c in node.named_children if c.type == "call_expression"), None)
            decorated = _decorator_class(node)
            if call is None or decorated is None or field(decorated, "name") is None:
                continue
            _target, decorator_name = call_name(call, parsed.source)
            class_name = text(field(decorated, "name"), parsed.source)
            arguments = call_arguments(call)
            options = object_pairs(arguments[0], parsed.source) if arguments else {}
            if decorator_name == "Component":
                facts.components.append({
                    "name": class_name, "kind": "angular", "file": facts.path, "line": parsed.line(decorated),
                    "selector": string_value(unwrap(options.get("selector")), parsed.source),
                    "template_url": string_value(unwrap(options.get("templateUrl")), parsed.source),
                    "inline_template": string_value(unwrap(options.get("template")), parsed.source) or "",
                    "tags": [], "identifiers": None, **angular_interface(decorated, parsed, options)})
            elif decorator_name == "NgModule" and options.get("bootstrap") is not None:
                facts.bootstrap += [text(item, parsed.source) for item in options["bootstrap"].named_children
                                    if item.type == "identifier"]
            elif decorator_name == "Injectable":
                injectable = facts.bindings.get("Injectable")
                facts.stores.append({"name": class_name, "kind": "service", "file": facts.path, "line": parsed.line(decorated),
                                     "origin": "import" if injectable == ("@angular/core", "Injectable") else "name"})
    if framework == "react":
        routes: list[dict[str, Any]] = []
        _jsx_routes(parsed.root, parsed, "", routes, facts.path)
        if routes:
            facts.route_lists.append((routes[0]["line"], routes))
        for node in parsed.root.named_children:
            for target in ([node] if node.type != "export_statement" else node.named_children):
                candidates = []
                if target.type in ("function_declaration", "class_declaration") and field(target, "name") is not None:
                    candidates.append((text(field(target, "name"), parsed.source), target))
                elif target.type in ("lexical_declaration", "variable_declaration"):
                    candidates.extend((text(field(d, "name"), parsed.source), d) for d in target.named_children
                                      if d.type == "variable_declarator" and field(d, "name") is not None
                                      and field(d, "value") is not None)
                for name, body in candidates:
                    if name[:1].isupper() and _has_jsx(body):
                        facts.components.append({"name": name, "kind": "react", "file": facts.path,
                                                 "line": parsed.line(body), "tags": _jsx_names(body, parsed),
                                                 "_function": body, "_parsed": parsed})


def _file_routes(files: list[str], app: dict[str, Any]) -> list[dict[str, Any]]:
    """File-based routes of Next.js (pages/ and app/), Nuxt (pages/) and SvelteKit (routes/**/+page.svelte)."""
    routes = []
    for path in files:
        if app["meta_framework"] == "sveltekit":
            match = re.match(r"^(?:src/)?routes/(?:(.+)/)?\+page\.svelte$", path)
            if not match:
                continue
            # The same shape as a Next.js app route, `<folders>/page`, so the segment rules below apply.
            folder, rest, suffix = "app", ((match.group(1) or "") + "/page").lstrip("/"), "svelte"
        else:
            match = re.match(r"^(?:src/)?(pages|app)/(.+)\.(vue|tsx|jsx|ts|js)$", path)
            if not match:
                continue
            folder, rest, suffix = match.groups()
        if app["meta_framework"] == "nuxt":
            if folder != "pages" or suffix != "vue":
                continue
        elif folder == "app":
            if not rest.endswith("page") or (rest != "page" and not rest.endswith("/page")):
                continue
            rest = rest[:-4].rstrip("/")
        elif suffix not in ("tsx", "jsx", "js", "ts") or rest.startswith(("api/", "_")):
            continue
        segments = []
        for segment in rest.split("/"):
            if segment == "index" or (segment.startswith("(") and segment.endswith(")")):
                continue
            segment = re.sub(r"^\[\[?\.\.\.(\w+)\]?\]$", r"*", segment)
            segment = re.sub(r"^\[(\w+)\]$", r":\1", segment)
            segments.append(re.sub(r"^_(\w+)$", r":\1", segment))
        routes.append({"path": "/" + "/".join(segments), "line": 1, "kind": "file", "component": None, "module": None,
                       "lazy": False, "redirect": None, "children_module": None, "source_file": path, "file": path})
    return routes


# ── assembly ─────────────────────────────────────────────────────────────────

_CONFIG_NAMES = ("tsconfig.json", "tsconfig.base.json", "tsconfig.app.json", "jsconfig.json")


def _project_relative(path: str) -> str:
    """A normalized path relative to the application root; "" for the root itself."""
    normal = posixpath.normpath(path)
    return "" if normal == "." else normal.lstrip("/")


def _config_paths(app_root: Path, rel: str, data: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    """`baseUrl` and `paths` of one tsconfig, merged over its relative `extends` chain, as project-relative paths.

    A config named by `extends` that is a package (`@vue/tsconfig/...`), missing, or unreadable is skipped."""
    merged: dict[str, Any] = {}
    extends = data.get("extends")
    for parent in [extends] if isinstance(extends, str) else extends if isinstance(extends, list) else []:
        if depth >= MAX_HOPS or not isinstance(parent, str) or not parent.startswith("."):
            continue
        parent_rel = _project_relative(posixpath.join(posixpath.dirname(rel), parent))
        if not parent_rel.endswith(".json"):
            parent_rel += ".json"
        if (app_root / parent_rel).is_file():
            merged.update(_config_paths(app_root, parent_rel, _read_json(app_root / parent_rel), depth + 1))
    options = data.get("compilerOptions") or {}
    here = posixpath.dirname(rel)
    if options.get("baseUrl") is not None:
        merged["base"] = _project_relative(posixpath.join(here, str(options["baseUrl"])))
    if isinstance(options.get("paths"), dict):
        # `paths` are relative to `baseUrl` when one is set (here or inherited), else to the declaring config.
        merged["paths"] = options["paths"]
        merged["paths_base"] = merged.get("base", _project_relative(here))
    return merged


def _config_options(app_root: Path, names: Iterable[str] = _CONFIG_NAMES) -> list[dict[str, Any]]:
    """`baseUrl` and `paths` of each tsconfig the project uses: the usual names and every config they
    reference (`references`), each merged over its `extends` chain. Missing references are skipped."""
    found: list[dict[str, Any]] = []
    queue, seen = list(names), set()
    while queue and len(seen) < 32:
        rel = _project_relative(queue.pop(0))
        if (app_root / rel).is_dir():
            rel = _project_relative(posixpath.join(rel, "tsconfig.json"))
        if rel in seen or not (app_root / rel).is_file():
            continue
        seen.add(rel)
        data = _read_json(app_root / rel)
        found.append(_config_paths(app_root, rel, data))
        for reference in data.get("references") or []:
            if isinstance(reference, dict) and isinstance(reference.get("path"), str):
                queue.append(posixpath.join(posixpath.dirname(rel), reference["path"]))
    return found


class _Aliases:
    """What the configs of one folder say about import specifiers."""

    def __init__(self, configs: list[dict[str, Any]]) -> None:
        self.aliases: list[tuple[str, str]] = []
        self.exact: dict[str, str] = {}
        self.bases: list[str] = []
        for options in configs:
            if options.get("base") is not None and options["base"] not in self.bases:
                self.bases.append(options["base"])
            base = options.get("paths_base", "")
            for pattern, targets in (options.get("paths") or {}).items():
                if isinstance(targets, list) and targets and "*" not in pattern and "*" not in str(targets[0]):
                    self.exact.setdefault(pattern, _project_relative(posixpath.join(base, str(targets[0]))))
                if isinstance(targets, list) and targets and pattern.endswith("/*") and str(targets[0]).endswith("/*"):
                    target = _project_relative(posixpath.join(base, str(targets[0])[:-2]))
                    self.aliases.append((pattern[:-1], f"{target}/" if target else ""))


class _Resolver:
    """Resolve an import specifier to a project file: with the config of the importer's folder, else of the nearest folder
    above it, and then with the configs of the application's root."""

    def __init__(self, app_root: Path, files: set[str]) -> None:
        self.app_root = app_root
        self.files = files
        self.unreadable: set[str] = set()                    # configs that were passed over
        self._nearest: dict[str, _Aliases | None] = {"": None}
        self.root = _Aliases(_config_options(app_root))
        source_dir = "src/" if any(path.startswith("src/") for path in files) else ""
        self.root.aliases.extend([("@/", source_dir), ("~/", source_dir), ("~~/", ""), ("@@/", "")])

    def _config_of(self, folder: str) -> _Aliases | None:
        """The nearest config below the application's root, or None when the root's configs are the nearest."""
        if folder in self._nearest:
            return self._nearest[folder]
        found = None
        for name in ("tsconfig.json", "jsconfig.json"):
            rel = posixpath.join(folder, name)
            if not (self.app_root / rel).is_file():
                continue
            if _read_json(self.app_root / rel):
                found = _Aliases(_config_options(self.app_root, [rel]))
                break
            if (self.app_root / rel).read_text(encoding="utf-8", errors="replace").strip() != "{}":
                self.unreadable.add(rel)
        self._nearest[folder] = found or self._config_of(posixpath.dirname(folder))
        return self._nearest[folder]

    def _existing(self, path: str) -> str | None:
        path = posixpath.normpath(path)
        if path in self.files:
            return path
        for suffix in _RESOLVE_SUFFIXES:
            if path + suffix in self.files:
                return path + suffix
        for suffix in _RESOLVE_SUFFIXES:
            if f"{path}/index{suffix}" in self.files:
                return f"{path}/index{suffix}"
        return None

    def resolve(self, specifier: str, importer: str) -> str | None:
        if specifier.startswith("."):
            return self._existing(posixpath.join(posixpath.dirname(importer), specifier))
        nearest = self._config_of(posixpath.dirname(importer))
        for config in [nearest, self.root] if nearest else [self.root]:
            if specifier in config.exact:
                found = self._existing(config.exact[specifier])
                if found:
                    return found
            for prefix, target in config.aliases:
                if specifier.startswith(prefix):
                    found = self._existing(target + specifier[len(prefix):])
                    if found:
                        return found
            for base in config.bases:                    # `import('libs/x/x.module')` is relative to baseUrl
                found = self._existing(posixpath.join(base, specifier))
                if found:
                    return found
        return None


# The bootstrapper's JavaScript facts resolve imports the same way (@.archcore/test-bootstrapper/javascript-facts-come-from-tree-sitter.adr.md).
ImportResolver = _Resolver


def _list_files(app_root: Path) -> tuple[list[str], bool]:
    files, truncated = [], False
    for directory, dirs, names in os.walk(app_root):
        dirs[:] = sorted(name for name in dirs if name.lower() not in SKIP_DIRS)
        for name in sorted(names):
            if not name.lower().endswith((*_SOURCE_SUFFIXES, ".html")) or _SKIP_FILE.search(name):
                continue
            if len(files) >= MAX_FILES:
                truncated = True
                break
            files.append((Path(directory) / name).relative_to(app_root).as_posix())
    return files, truncated


_TEST_FILE = re.compile(r"\.(spec|test)\.[cm]?[jt]sx?$")
MAX_TEST_FILES, MAX_COMPONENT_TESTS = 2000, 20


def _list_tests(app_root: Path) -> list[str]:
    """Test files: `*.spec.*` / `*.test.*`, or any script under `__tests__` (frontend-tests-and-vitals clause 2)."""
    skip = SKIP_DIRS - {"__tests__"}
    found: list[str] = []
    for directory, dirs, names in os.walk(app_root):
        dirs[:] = sorted(name for name in dirs if name.lower() not in skip)
        in_tests = "__tests__" in Path(directory).relative_to(app_root).parts
        for name in sorted(names):
            if _TEST_FILE.search(name) or (in_tests and re.search(r"\.[cm]?[jt]sx?$", name)):
                found.append((Path(directory) / name).relative_to(app_root).as_posix())
                if len(found) >= MAX_TEST_FILES:
                    return found
    return found


def _component_tests(app_root: Path, components: list[dict[str, Any]], resolver: "_Resolver", defining_files) -> None:
    """Set ``component["tests"]``: test files importing the component's file, followed through barrels. Test files
    are read for their imports only, so they never add components, routes or requests to the map."""
    by_file: dict[str, list[dict[str, Any]]] = {}
    for component in components:
        component["tests"] = []
        by_file.setdefault(component["file"], []).append(component)
    for path in _list_tests(app_root):
        full = app_root / path
        try:
            if full.stat().st_size > MAX_FILE_BYTES:
                continue
            blocks, _template = parse_file(Path(path).suffix.lower(), full.read_bytes())
        except (OSError, ValueError, RuntimeError):
            continue
        entry = _File(path)
        for parsed in blocks:
            _collect_imports(parsed, entry)
        reached: set[str] = set()
        for specifier, names in [*entry.imports.items(), *((s, []) for s in entry.lazy_imports)]:
            target = resolver.resolve(specifier, path)
            if not target:
                continue
            reached.add(target)
            for name in names or ():
                reached.update(defining_files(target, name))
        for file in reached:
            for component in by_file.get(file, []):
                if path not in component["tests"]:
                    component["tests"].append(path)
    for component in components:
        component["tests"] = sorted(component["tests"])[:MAX_COMPONENT_TESTS]


def _svelte_component_name(path: str) -> str:
    """`Card.svelte` -> `Card`; SvelteKit `routes/orders/[id]/+page.svelte` -> `OrdersIdPage`."""
    stem = Path(path).stem
    if not stem.startswith("+"):
        return _vue_component_name(path)
    parts = Path(path).parts
    folders = parts[parts.index("routes") + 1:-1] if "routes" in parts else parts[:-1]
    words = [re.sub(r"[^A-Za-z0-9]", "", folder) for folder in folders if not folder.startswith("(")]
    return "".join(word[:1].upper() + word[1:] for word in words if word) + stem[1:].capitalize()


def _vue_component_name(path: str) -> str:
    stem = Path(path).stem
    if stem.lower() == "index":
        stem = Path(path).parent.name or stem
    return _pascal(stem)


def _segments_match(pattern: str, target: str) -> bool:
    left, right = pattern.strip("/").split("/"), target.strip("/").split("/")
    return len(left) == len(right) and all(a == b or a.startswith(":") or b.startswith(":") for a, b in zip(left, right))


def _resolve_redirects(routes: list[dict[str, Any]]) -> None:
    """Give each redirect its absolute target path and the component it finally lands on.

    Sets ``redirect_to``, ``redirect_component_id`` and ``redirect_shadowed``. Angular resolves a relative
    ``redirectTo`` against the route's parent, and uses the first route that matches a path, so a redirect after
    a component route of the same path in the same list never applies.
    """
    landing: list[dict[str, Any]] = [route for route in routes if route.get("component_id")]
    redirects = [route for route in routes if route.get("redirect") is not None and not route.get("component_id")]

    def land(path: str, origin: dict[str, Any]) -> dict[str, Any] | None:
        return next((route for route in landing if _segments_match(route["path"], path) and _same_app(origin, route)), None)

    def target_of(route: dict[str, Any]) -> str:
        redirect = route["redirect"]
        if redirect.startswith("/"):
            return _join_route("", redirect)
        own, segment = route["path"], (route.get("segment") or "").strip("/")
        parent = own[: -len(segment)].rstrip("/") if segment and own.endswith(segment) else own
        return _join_route(parent, redirect)

    for route in routes:
        route["redirect_to"] = route["redirect_component_id"] = None
        route["redirect_shadowed"] = False
    for route in redirects:
        shadow = next((other for other in landing if other["path"] == route["path"]
                       and route.get("group") is not None and other.get("group") == route["group"]
                       and other["line"] < route["line"]), None)
        if shadow is not None:
            route["redirect_shadowed"] = True
            route["redirect_component_id"] = shadow["component_id"]
            continue
        target = target_of(route)
        route["redirect_to"] = target
        for _hop in range(5):
            found = land(target, route)
            if found is not None:
                route["redirect_component_id"] = found["component_id"]
                break
            nxt = next((item for item in redirects if _segments_match(item["path"], target) and item is not route
                        and _same_app(route, item)), None)
            if nxt is None or nxt["redirect"] is None:
                break
            target = target_of(nxt)


_TEMPLATE_MEMBER = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\??\.\s*([A-Za-z_$][\w$]*)")
_TEMPLATE_NAME = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)(?![\w$])(?!\s*\??\.)")
_MAX_REACH_STEPS = 5000


class _CallReach:
    """The requests a component reaches through the modules it imports.

    It follows what the component's code references (functions, object members, class methods, members of
    injected services) through imports, barrels, and sibling declarations to the declarations that make
    requests. Where the code does not show which declaration is used (a default-exported object, an inherited
    method, an injected service used as a whole, a module no declaration of which is named), it falls back to
    every request of that module and of the modules it imports; those requests are *unresolved*.
    """

    def __init__(self, facts: dict[str, _File], resolver: "_Resolver", imports: dict[str, list[str]],
                 imported_files: Any, defining_files: Any, http_calls: list[dict[str, Any]],
                 component_units: set[tuple[str, str]], component_files: set[str]) -> None:
        self.facts, self.resolver, self.imports = facts, resolver, imports
        self.imported_files, self.defining_files = imported_files, defining_files
        self.component_units, self.component_files = component_units, component_files
        # file -> owner -> [(request id, member or None)]; owner "" holds module-level requests
        self.calls: dict[str, dict[str, list[tuple[int, str | None]]]] = {}
        for call in http_calls:
            entry = facts.get(call["file"])
            parts = (call.get("symbol") or "").split(".")
            owner = parts[0] if entry is not None and parts[0] in entry.units else ""
            member = parts[1] if owner and len(parts) > 1 else None
            self.calls.setdefault(call["file"], {}).setdefault(owner, []).append((call["id"], member))
        self._files_cache: dict[str, set[int]] = {}

    def of(self, component: dict[str, Any], markup: str) -> tuple[set[int], set[int]]:
        """(resolved, unresolved) request ids reached from ``component``; ``markup`` is its template."""
        path, name = component["file"], component["name"]
        entry = self.facts[path]
        self.resolved: set[int] = set()
        self.unresolved: set[int] = set()
        self.seen: set[tuple[str, str, str | None, tuple[str, str]]] = set()
        self.steps = 0
        # (file, unit, receiver, root, member): ``receiver`` is the class `this` is, which may extend ``unit``
        work: list[tuple[str, str, tuple[str, str] | None, str, str | None]] = []
        if component["kind"] != "vue" and name in entry.units:
            self.seen.add((path, name, None, (path, name)))
            work.extend(self._unit_refs(path, name, None, (path, name)))
        else:                                                   # a Vue SFC: its whole script runs for the component
            for owner in entry.units:
                self.seen.add((path, owner, None, (path, owner)))
                work.extend(self._unit_refs(path, owner, None, (path, owner)))
        receiver = (path, name) if name in entry.units else None
        work.extend((path, name, receiver, root, member) for root, member in entry.module_refs)
        work.extend((path, name, receiver, root, member) for root, member in self._template_refs(entry, markup))
        # An import or injected service no code names makes no request for the component: it is a type, or unused.
        while work and self.steps < _MAX_REACH_STEPS:
            self.steps += 1
            work.extend(self._follow(*work.pop()))
        return self.resolved, self.unresolved

    def of_refs(self, file: str, refs: frozenset) -> tuple[set[int], set[int]]:
        """(resolved, unresolved) request ids reached from references made in ``file``: a route's resolver,
        guard, or data function, such as ``UserResolver`` or ``() => inject(Auth).check()``."""
        self.resolved, self.unresolved = set(), set()
        self.seen, self.steps = set(), 0
        if file not in self.facts:
            return self.resolved, self.unresolved
        work: list[Any] = [(file, "", None, root, member) for root, member in refs]
        while work and self.steps < _MAX_REACH_STEPS:
            self.steps += 1
            work.extend(self._follow(*work.pop()))
        return self.resolved, self.unresolved

    def _template_refs(self, entry: _File, markup: str) -> set[tuple[str, str | None]]:
        if not markup:
            return set()
        known = set(entry.bindings) | set(entry.units)
        found: set[tuple[str, str | None]] = set()
        for root, member in _TEMPLATE_MEMBER.findall(markup):
            if root in entry.field_origins:
                found.add((f"this.{root}", member))
            elif root in known:
                found.add((root, member))
        for root in _TEMPLATE_NAME.findall(markup):
            if root in entry.field_origins:
                found.add((f"this.{root}", None))
            elif root in known:
                found.add((root, None))
        return found

    def _unit_refs(self, file: str, owner: str, member: str | None, receiver: tuple[str, str]) -> list[Any]:
        """Visit one declaration (or one member of it): record its requests, return its references."""
        unit = self.facts[file].units[owner]
        refs = set(unit.refs)
        calls = self.calls.get(file, {})
        for request, call_member in calls.get(owner, []):
            if member is None or call_member is None or call_member == member:
                self.resolved.add(request)
        if unit.members is not None:
            for name, member_refs in unit.members.items():
                if member is None or name == member:
                    refs |= member_refs
        for request, _member in calls.get("", []):
            self.resolved.add(request)                          # module-level code runs when the module loads
        return [(file, owner, receiver, root, ref_member) for root, ref_member in refs]

    def _visit(self, file: str, owner: str, member: str | None, receiver: tuple[str, str] | None = None) -> list[Any]:
        entry = self.facts.get(file)
        if entry is None or file in self.component_files and (file, owner) in self.component_units:
            return []                                           # a child component's requests are its own
        if owner not in entry.units:
            self._whole(file)
            return []
        receiver = receiver or (file, owner)
        unit = entry.units[owner]
        if member is not None and (unit.members is None or member not in unit.members):
            if member in unit.fields:
                member = ""                                     # a property: only the initializers run
            elif unit.bases:                                    # inherited: look in the class it extends
                return [(file, owner, receiver, f"extends:{base}", member) for base in unit.bases]
            elif unit.members is not None:                      # declared nowhere the map can see
                self._whole(file)
                return []
            else:
                member = None                                   # `useStore().x`, `api.x` on a plain value
        if (file, owner, member, receiver) in self.seen or (file, owner, None, receiver) in self.seen:
            return []
        self.seen.add((file, owner, member, receiver))
        return self._unit_refs(file, owner, member, receiver)

    def _this(self, receiver: tuple[str, str] | None, member: str | None) -> list[Any]:
        """`this.member()`: the receiver's own method, else the nearest class it extends that declares it, so an
        override in a subclass wins over the base method that calls it."""
        if receiver is None or not member:
            return []
        file, owner = receiver
        unit = self.facts[file].units.get(owner)
        if unit is None or member in unit.fields:
            return []
        if unit.members is not None and member in unit.members:
            return self._visit(file, owner, member, receiver)
        return [(file, owner, receiver, f"extends:{base}", member) for base in unit.bases]

    def _follow(self, file: str, unit: str, receiver: tuple[str, str] | None, root: str, member: str | None) -> list[Any]:
        entry = self.facts[file]
        if root == "this":
            return self._this(receiver, member)
        inherited = root.startswith("extends:")
        if inherited:                                           # looking up a member in a base class
            root = root[len("extends:"):]
            if receiver is not None and (file, root) != receiver and root in entry.units:
                return self._inherited(file, root, member, receiver)
        through = receiver if inherited else None
        if root.startswith("this."):
            binding = entry.field_origins.get(root[5:])
            if binding is None:
                return []
            target = self.resolver.resolve(binding[0], file)
            if target is None:
                return []                                       # a package: HttpClient, Store, Router
            if member is None:
                self._whole(target, binding[1])
                return []
            return self._imported(target, binding[1], member)
        binding = entry.bindings.get(root)
        if binding is not None:
            target = self.resolver.resolve(binding[0], file)
            if target is None:
                return []
            if binding[1] == "*":
                if member is None:
                    self._whole(target)
                    return []
                return self._imported(target, member, None)
            if binding[1] == "default":
                named = self.facts[target].default_export if target in self.facts else None
                if named is None:
                    self._whole(target)
                    return []
                return self._imported(target, named, member, through)
            return self._imported(target, binding[1], member, through)
        if root in entry.units and root != unit:
            return self._visit(file, root, member)
        return []

    def _inherited(self, file: str, owner: str, member: str | None, receiver: tuple[str, str]) -> list[Any]:
        """``member`` of the base class ``owner``, called on an instance of ``receiver``."""
        unit = self.facts[file].units.get(owner)
        if unit is None or member is None:
            return []
        return self._visit(file, owner, member, receiver)

    def _imported(self, target: str, name: str, member: str | None, receiver: tuple[str, str] | None = None) -> list[Any]:
        files = self.defining_files(target, name)
        if not files:
            self._whole(target)
            return []
        work: list[Any] = []
        for file in files:
            work.extend(self._visit(file, name, member, receiver))
        return work

    def _whole(self, file: str, name: str | None = None) -> None:
        """Every request of ``file`` (or of the file declaring ``name`` behind a barrel) and of what it imports."""
        for target in (self.defining_files(file, name) or [file]) if name else [file]:
            if target in self.component_files:
                continue                                        # a child component's requests are its own
            if target not in self._files_cache:
                reached: set[int] = set()
                frontier, visited = [target], {target}
                reached.update(request for owner in self.calls.get(target, {}).values() for request, _m in owner)
                for _depth in range(_REACH_DEPTH):
                    following = []
                    for current in frontier:
                        for edge in self.imports.get(current, []):
                            for found in self.imported_files(current, edge):
                                if found in visited or found in self.component_files:
                                    continue
                                visited.add(found)
                                following.append(found)
                                reached.update(request for owner in self.calls.get(found, {}).values() for request, _m in owner)
                    frontier = following
                self._files_cache[target] = reached
            self.unresolved |= self._files_cache[target]


def unresolved_notes(http_calls: list[dict[str, Any]], routes: list[dict[str, Any]]) -> list[str]:
    """What the map could not work out, for the reader of the page."""
    notes = []
    unresolved_calls = sum(1 for call in http_calls if call["url"] is None)
    if unresolved_calls:
        notes.append(f"{unresolved_calls} HTTP call(s) build their address at run time and have no path template.")
    unresolved_routes = sum(1 for route in routes if not route["component_id"] and not route["redirect"])
    if unresolved_routes:
        notes.append(f"{unresolved_routes} route(s) could not be linked to a component.")
    return notes


def build_ui_map(root: str | Path, app: dict[str, Any] | None = None, *, apps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The UI map of one front-end application under ``root``.

    ``app`` is one entry from :func:`find_apps`; when omitted, the first application found is used.
    ``apps`` replaces the search when the applications are already decided.
    """
    root = Path(root)
    apps = find_apps(root) if apps is None else apps
    app = app or (apps[0] if apps else None)
    if app is None:
        return {"extractor_version": EXTRACTOR_VERSION, "framework": None, "apps": [], "routes": [], "components": [],
                "stores": [], "http_calls": [], "models": [], "notes": ["No Angular, React, Vue, or Svelte application was found."],
                "files_scanned": 0}
    framework = app["framework"]
    app_root = root / app["root"] if app["root"] else root
    paths, truncated = _list_files(app_root)
    known = set(paths)
    notes: list[str] = []
    incomplete: list[str] = []                          # what was not read: a request there is missing from the map
    if truncated:
        incomplete.append(f"Only the first {MAX_FILES} source files were read.")
    facts: dict[str, _File] = {}
    parsed_blocks: dict[str, list[Parsed]] = {}
    templates: dict[str, str] = {}
    unparsed = 0
    for path in paths:
        full = app_root / path
        try:
            if full.stat().st_size > MAX_FILE_BYTES:
                unparsed += 1
                continue
            source = full.read_bytes()
        except OSError:
            unparsed += 1
            continue
        if path.endswith(".html"):
            templates[path] = source.decode("utf-8", errors="replace")
            continue
        entry = facts[path] = _File(path)
        try:
            blocks, template = parse_file(Path(path).suffix.lower(), source)
        except (ValueError, RuntimeError):
            unparsed += 1
            continue
        entry.template = template.decode("utf-8", errors="replace")
        for parsed in blocks:                    # imports and constants of every file first, so values resolve across files
            _collect_imports(parsed, entry)
        parsed_blocks[path] = blocks
    if unparsed:
        incomplete.append(f"{unparsed} file(s) were too large or unreadable and were skipped.")
    notes += incomplete

    resolver = _Resolver(app_root, known)
    values = _Values(facts, resolver)
    for entry in facts.values():
        entry.constants.values = values
    for path, blocks in parsed_blocks.items():
        entry = facts[path]
        for parsed in blocks:
            _scan(parsed, entry, framework, imports_collected=True)
        if path.endswith(".vue"):
            entry.components.append({"name": _vue_component_name(path), "kind": "vue", "file": path, "line": 1, "tags": []})
        elif path.endswith(".svelte"):
            entry.components.append({"name": _svelte_component_name(path), "kind": "svelte", "file": path, "line": 1,
                                     "tags": []})
    imports: dict[str, list[str]] = {}
    imported_names: dict[str, dict[str, set[str]]] = {}
    for path, entry in facts.items():
        targets: list[str] = []
        for specifier, names in [*entry.imports.items(), *((s, []) for s in entry.lazy_imports)]:
            resolved = resolver.resolve(specifier, path)
            if resolved and resolved != path:
                if resolved not in targets:
                    targets.append(resolved)
                imported_names.setdefault(path, {}).setdefault(resolved, set()).update(names)
        imports[path] = targets

    # Components, with an id that stays unique when two files define the same name.
    components: list[dict[str, Any]] = []
    by_file: dict[str, list[dict[str, Any]]] = {}
    for entry in facts.values():
        for component in entry.components[: MAX_ITEMS - len(components)]:
            component["id"] = f"{component['file']}#{component['name']}"
            components.append(component)
            by_file.setdefault(component["file"], []).append(component)
    by_name: dict[str, list[dict[str, Any]]] = {}
    for component in components:
        by_name.setdefault(component["name"], []).append(component)
    by_selector: dict[str, list[dict[str, Any]]] = {}
    for component in components:
        if component.get("selector") and re.fullmatch(r"[a-z][\w-]*", component["selector"]):
            by_selector.setdefault(component["selector"], []).append(component)
    # The applications of an Nx or Angular CLI workspace, and which of them each file is part of.
    membership = Membership(workspace_apps(app_root, known, _read_json), imports, by_file)

    stores: list[dict[str, Any]] = []
    for entry in facts.values():
        for store in entry.stores:
            store["id"] = f"{store['file']}#{store['name']}"
            if len(stores) < MAX_ITEMS and all(s["id"] != store["id"] for s in stores):
                stores.append(store)
    stores_by_file: dict[str, list[dict[str, Any]]] = {}
    for store in stores:
        stores_by_file.setdefault(store["file"], []).append(store)

    http_calls: list[dict[str, Any]] = []
    calls_by_file: dict[str, list[int]] = {}
    for entry in facts.values():
        for call in entry.http_calls:
            if len(http_calls) >= MAX_ITEMS:
                break
            call["id"] = len(http_calls)
            calls_by_file.setdefault(call["file"], []).append(call["id"])
            http_calls.append(call)

    models = [model for entry in facts.values() for model in entry.models][:MAX_ITEMS]

    def pick(name: str, importer: str) -> dict[str, Any] | None:
        """The component called ``name`` as seen from ``importer``: same file, then an imported file, then a unique name."""
        candidates = by_name.get(name) or []
        for candidate in candidates:
            if candidate["file"] == importer or candidate["file"] in imports.get(importer, []):
                return candidate
        return candidates[0] if len(candidates) == 1 else None

    component_files = set(by_file)

    def defining_files(file: str, name: str, depth: int = 0) -> list[str]:
        """The file(s) that declare ``name``, followed through ``export ... from`` barrels."""
        entry = facts.get(file)
        if entry is None or (not entry.reexports and (name in entry.exports or not entry.exports)):
            return [file]
        if name in entry.exports:
            return [file]
        if depth >= 5:
            return []
        for specifier, names in entry.reexports:
            if names is not None and name not in names:
                continue
            source = resolver.resolve(specifier, file)
            found = defining_files(source, name, depth + 1) if source else []
            if found:
                return found
        return []

    def imported_files(importer: str, target: str) -> list[str]:
        """Files a component really depends on through one import: a barrel narrows to the names imported from it."""
        entry = facts.get(target)
        names = imported_names.get(importer, {}).get(target, set())
        if entry is None or not entry.reexports or not names:
            return [target]
        found: list[str] = []
        for name in sorted(names):
            for file in defining_files(target, name):
                if file not in found:
                    found.append(file)
        return found

    trace = _FieldTrace(facts, parsed_blocks, resolver, defining_files)
    trace.run(http_calls)
    field_reads, reads_incomplete = trace.reads, trace.incomplete
    dynamic_inline: set[str] = set()
    template_tags: set[str] = set()                          # every tag any template uses, for unused components
    reach = _CallReach(facts, resolver, imports, imported_files, defining_files, http_calls,
                       {(c["file"], c["name"]) for c in components}, component_files)
    for component in components:
        path = component["file"]
        entry = facts[path]
        used: list[str] = []
        if component["kind"] == "react":
            used = [found["id"] for tag in component["tags"] if (found := pick(tag, path))]
        elif component["kind"] in ("vue", "svelte"):
            tags = {_pascal(tag) for tag in _TEMPLATE_TAG.findall(entry.template)}
            if component["kind"] == "svelte":
                tags = {tag for tag in tags if tag[:1].isupper()}
            used = [found["id"] for tag in sorted(tags) if (found := pick(tag, path))]
        else:
            markup = component.get("inline_template") or ""
            if component.get("template_url"):
                markup += templates.get(posixpath.normpath(posixpath.join(posixpath.dirname(path), component["template_url"])), "")
            used = [nearest(by_selector[tag], component, membership)["id"] for tag in sorted(set(_TEMPLATE_TAG.findall(markup))) if tag in by_selector]
        component["uses"] = [item for item in dict.fromkeys(used) if item != component["id"]]
        component["stores"] = [store["id"] for target in imports.get(path, []) for store in stores_by_file.get(target, [])
                               if store["name"] in imported_names.get(path, {}).get(target, set())
                               or store["name"] in entry.identifiers]
        component["stores"] += [store["id"] for store in stores_by_file.get(path, []) if store["id"] not in component["stores"]]
        component["http_calls"] = list(calls_by_file.get(path, []))
        # Requests made by the services, stores, and API modules this component imports (not by child components):
        # traced to the functions and methods it uses where the code shows them, else every request of the module.
        markup = entry.template if component["kind"] == "vue" else markup if component["kind"] == "angular" else ""
        resolved, unresolved = reach.of(component, markup)
        own = set(component["http_calls"])
        component["via_imports"] = sorted((resolved | unresolved) - own)
        component["via_imports_unresolved"] = sorted(unresolved - resolved - own)
        reached_calls = [*component["http_calls"], *component["via_imports"]]
        trace.type_reads(component, reached_calls, http_calls)
        lookup = _type_lookup(entry, facts, resolver, defining_files)
        if component["kind"] == "react" and component.get("_function") is not None:
            component.update(react_interface(component.pop("_function"), component.pop("_parsed"), lookup))
        elif component["kind"] == "vue":
            component.update(vue_interface(parsed_blocks.get(path, []), entry.template, lookup))
        elif component["kind"] == "svelte":
            component.update(svelte_interface(parsed_blocks.get(path, []), lookup))
        component.setdefault("inputs", [])
        component.setdefault("outputs", [])
        component.setdefault("inputs_complete", True)
        component["layout"] = bool(_OUTLET_TAGS & set(component.get("tags") or [])) or bool(_LAYOUT_FILES.search(path))
        react_slots = component.pop("slots", [])
        component["slots"] = list(react_slots)
        for markup_text, markup_file, first_line in _templates_of(component, entry, templates, app_root):
            trace.template_reads(component, reached_calls, markup_text, markup_file, first_line)
            component["slots"] += [name for name in slots(markup_text) if name not in component["slots"]]
            if _DYNAMIC_TEMPLATE.search(markup_text):
                dynamic_inline.add(markup_file)
            template_tags.update(_TEMPLATE_TAG.findall(markup_text))
            if _OUTLET_TAGS & set(_TEMPLATE_TAG.findall(markup_text)):
                component["layout"] = True
        # Reads in its own file and template, and in the services, hooks and API modules it imports on the way to
        # the request; a shared service's reads do not count for components that never import that service.
        imported_modules = _modules_reached(path, imports, imported_files, component_files)
        component["field_reads"] = _unique_reads([
            read for call_id in reached_calls for read in field_reads.get(call_id, [])
            if read.get("_owner", component["id"]) == component["id"]
            and (read["file"] == path or read.get("_owner") or read["file"] in imported_modules)])
        component["field_reads_incomplete"] = sorted(
            call_id for call_id in set(reached_calls)
            if (path, call_id) in reads_incomplete or (http_calls[call_id]["file"], call_id) in reads_incomplete)
        for key in ("tags", "identifiers", "inline_template", "template_url"):
            component.pop(key, None)
    for call in http_calls:
        call.pop("_response_array", None)

    # Routes: configured lists first, then file-based ones.
    routes: list[dict[str, Any]] = []
    pending = [(path, "", route_list) for path, entry in facts.items() for _line, route_list in entry.route_lists]
    route_files = {path for path, _prefix, _list in pending}

    def routing_files(module_file: str) -> list[str]:
        """The files with route lists a lazily loaded module brings in: itself or its routing module(s)."""
        if module_file in route_files:
            return [module_file]
        found: list[str] = []
        frontier, seen_files = [module_file], {module_file}
        for _depth in range(3):
            following: list[str] = []
            for current in frontier:
                for target in imports.get(current, []):
                    if target in seen_files:
                        continue
                    seen_files.add(target)
                    if target in route_files:
                        found.append(target)
                    else:
                        following.append(target)
            frontier = following
            if found:
                break
        return found

    container_components: dict[tuple, str] = {}            # a lazy-loading route's key -> its component id
    route_parents: dict[tuple, tuple | None] = {}           # a lazy-loading route's key -> its parent route's key
    # Every path prefix each route file is mounted under. A lazily loaded module's routes are relative to the
    # route that loads it, and that route may itself sit under another lazy module.
    # Each prefix also carries the resolvers and guards of the routes above it, which run for the module's routes.
    mounted: dict[str, dict[str, tuple]] = {}
    lazy_targets: set[str] = set()
    for path, _prefix, route_list in pending:
        for route in route_list:
            if route.get("children_module"):
                target = resolver.resolve(route["children_module"], path)
                if target:
                    lazy_targets.update(routing_files(target))
    work = [(path, "", (), None) for path in route_files if path not in lazy_targets]
    visited: set[tuple[str, str]] = set()
    mount_parent: dict[tuple[str, str], tuple | None] = {}   # (route file, prefix) -> the route that loads it
    while work and len(visited) < 5000:
        path, prefix, hooks, parent_key = work.pop()
        if (path, prefix) in visited:
            continue
        visited.add((path, prefix))
        mounted.setdefault(path, {}).setdefault(prefix, hooks)
        mount_parent.setdefault((path, prefix), parent_key)
        for _p, _pf, route_list in (item for item in pending if item[0] == path):
            for route in route_list:
                if route.get("children_module"):
                    target = resolver.resolve(route["children_module"], path)
                    for child_file in (routing_files(target) if target else []):
                        work.append((child_file, _join_route(prefix, route["path"].lstrip("/")) if prefix else route["path"],
                                     (*hooks, *route.get("hooks", ())), route.get("_key")))
    for path in route_files:
        mounted.setdefault(path, {"": ()})

    def mounts_of(files: set[str]) -> set[tuple[str, str]]:
        """(route file, prefix) pairs reached from the top-level route files among ``files``."""
        found: set[tuple[str, str]] = set()
        todo = [(path, "") for path in route_files if path not in lazy_targets and path in files]
        while todo and len(found) < 5000:
            path, prefix = todo.pop()
            if (path, prefix) in found:
                continue
            found.add((path, prefix))
            for _p, _pf, route_list in (item for item in pending if item[0] == path):
                for route in route_list:
                    target = resolver.resolve(route["children_module"], path) if route.get("children_module") else None
                    for child_file in (routing_files(target) if target else []):
                        todo.append((child_file, _join_route(prefix, route["path"].lstrip("/")) if prefix else route["path"]))
        return found

    app_mounts = {root: mounts_of(files) for root, files in membership.files.items()}

    def apps_of_route(path: str, prefix: str) -> list[str]:
        """The workspace applications that mount this route file at this prefix. One no list mounts counts by its file."""
        if (path, prefix) not in visited:
            return membership.of(path)
        return [root for root, mounts in app_mounts.items() if (path, prefix) in mounts]

    for path, _prefix, route_list in pending:
        for prefix in sorted(mounted[path]):
            for route in route_list:
                origin = route.get("defined_in") or path   # a route object imported from another file resolves from there
                target_file = resolver.resolve(route["module"], origin) if route.get("module") else None
                component = None
                if route.get("component"):
                    component = next((c for c in by_file.get(target_file or "", []) if c["name"] == route["component"]), None) \
                        or pick(route["component"], origin)
                elif target_file and len(by_file.get(target_file, [])) == 1:
                    component = by_file[target_file][0]
                if route.get("children_module"):
                    loaded = resolver.resolve(route["children_module"], origin)
                    if loaded and routing_files(loaded):
                        if component is not None and route.get("_key") is not None:
                            container_components[route["_key"]] = component["id"]
                            route_parents[route["_key"]] = route.get("_parent") or mount_parent.get((path, prefix))
                        continue                         # a container: its own routes are listed with this path as prefix
                routes.append({
                    "path": _join_route(prefix, route["path"].lstrip("/")) if prefix else route["path"],
                    "component": component["name"] if component else route.get("component"),
                    "component_id": component["id"] if component else None,
                    "file": component["file"] if component else target_file,
                    "source_file": path, "line": route["line"], "kind": route["kind"], "lazy": bool(route.get("lazy")),
                    "redirect": route.get("redirect"), "segment": route.get("segment") or "",
                    "group": f"{path}:{route['group']}" if route.get("group") is not None else None,
                    "_hooks": (*mounted[path][prefix], *route.get("hooks", ())),
                    "_key": route.get("_key"), "_parent": route.get("_parent") or mount_parent.get((path, prefix)),
                    **({"apps": apps_of_route(path, prefix)} if membership.apps else {}),
                })
    if app.get("meta_framework"):
        for route in _file_routes(paths, app):
            page = by_file.get(route["file"], [])
            routes.append({**{k: route[k] for k in ("path", "file", "source_file", "line", "kind", "lazy", "redirect")},
                           "component": page[0]["name"] if page else None,
                           "component_id": page[0]["id"] if page else None,
                           **({"apps": membership.of(route["file"])} if membership.apps else {})})
    routes.sort(key=lambda route: (route["path"], route["source_file"], route["line"]))
    if membership.apps:
        for component in components:
            component["apps"] = membership.of(component["file"])
    _resolve_redirects(routes)
    _link_layouts(components, routes, container_components, route_parents,
                  _root_components(facts, by_file, resolver, defining_files))
    _component_tests(app_root, components, resolver, defining_files)
    unused_note = _mark_unused(components, routes, facts, parsed_blocks, templates, resolver, defining_files, app_root,
                               app.get("meta_framework"), dynamic_inline, template_tags, bool(app.get("inertia")))
    # Requests the route's resolvers, guards, and data functions make before (or when leaving) its screen.
    traced_hooks: dict[tuple[str, frozenset], tuple[set[int], set[int]]] = {}
    for route in routes:
        hooks = route.pop("_hooks", ())
        if not hooks:
            continue
        resolved, unresolved = set(), set()
        for _kind, file, refs in hooks:
            if (file, refs) not in traced_hooks:
                traced_hooks[(file, refs)] = reach.of_refs(file, refs)
            resolved |= traced_hooks[(file, refs)][0]
            unresolved |= traced_hooks[(file, refs)][1]
        route["hooks"] = sorted({kind for kind, _file, _refs in hooks})
        route["guards"] = sorted({root for _kind, _file, refs in hooks for root, _member in refs
                                  if root not in ("this", "inject") and not root.startswith("this.")})
        route["http_calls"] = sorted(resolved | unresolved)
        route["http_calls_unresolved"] = sorted(unresolved - resolved)

    if app.get("inertia") and not routes:
        notes.append("This application uses Inertia: the back end chooses which page to render, "
                     "so there are no client-side routes.")
    notes += unresolved_notes(http_calls, routes)
    if resolver.unreadable:
        notes.append(f"{', '.join(sorted(resolver.unreadable)[:5])} could not be read, so its import aliases are not known.")
    return {
        "extractor_version": EXTRACTOR_VERSION, "framework": framework, "meta_framework": app.get("meta_framework"),
        "version": app.get("version"), "app_root": app["root"], "apps": apps, "files_scanned": len(facts),
        "routes": routes[:MAX_ITEMS], "components": components, "stores": stores, "http_calls": http_calls,
        "models": models, "imports": {path: targets for path, targets in imports.items() if targets}, "notes": notes,
        "incomplete": incomplete,
        **({"workspace_apps": membership.apps} if membership.apps else {}),
        **({"unused_note": unused_note} if unused_note else {}),
        "coupling": module_coupling(imports, list(facts)),
        "env_vars": _env_vars(facts),
    }
